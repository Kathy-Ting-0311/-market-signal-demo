import numpy as np
import pandas as pd

from .market import CALENDAR, session
from .rebalance import breaches, candidates, drift_settings, size, values, weights
from .research import (COST, FEATURES, THRESHOLD, aligned, chronological_splits, daily_frames, fit_ridge,
                       model_data, solve, statistics)
from .risk import ASSETS
from .valuation import fx_at

STRATEGIES = ("scheduled", "tolerance", "ridge")


def held_out_predictions(frame):
    data = model_data(frame)
    if len(data) < 180:
        return pd.Series(dtype=float)
    train, valid, test, boundaries = chronological_splits(data)
    if min(len(train), len(valid), len(test)) < 20:
        return pd.Series(dtype=float)
    features = list(FEATURES)
    model = fit_ridge(train, valid)
    eligible = data.loc[boundaries[1]:, features].dropna()
    # The realized label is unknown at decision time, including at the series end.
    return pd.Series(model.predict(eligible), index=eligible.index)


class Account:
    def __init__(self, cash):
        self.cash = self.initial = cash
        self.shares = {symbol: 0 for symbol in ASSETS[:-1]}
        self.peak = cash
        self.drawdown = self.notional = self.drift = 0.
        self.fills = self.outside = 0

    def snapshot(self, marks):
        return {"cash": self.cash, "buying_power": max(0., self.cash), "positions": [
            {"symbol": symbol, "quantity": quantity, "price": marks[symbol], "value": quantity * marks[symbol]}
            for symbol, quantity in self.shares.items()]}

    def trade(self, symbol, side, qty, price):
        direction = 1 if side == "buy" else -1
        self.shares[symbol] += direction * qty
        self.cash -= direction * qty * price
        self.notional += qty * price
        self.fills += 1

    def mark(self, marks, target, policy, cov):
        amounts = values(self.snapshot(marks))
        current = weights(amounts)
        equity = sum(amounts.values())
        self.peak = max(self.peak, equity)
        self.drawdown = min(self.drawdown, equity / self.peak - 1)
        self.drift += sum(abs(current[s] - target[s]) for s in ASSETS) / 2
        self.outside += bool(breaches(amounts, policy, cov))
        return equity


def compare(market, assessment, answers):
    frames = daily_frames(market, ASSETS[:-1])
    returns = aligned(frames)
    if len(returns) < 180:
        return None
    predictions = {s: held_out_predictions(frame) for s, frame in frames.items()}
    if any(series.empty for series in predictions.values()):
        return None
    first_signal = max(series.index[0] for series in predictions.values())
    panel = pd.concat({symbol: frame[["Open", "Close"]] for symbol, frame in frames.items()}, axis=1, join="inner").dropna()
    schedule = panel.index.searchsorted(first_signal, side="right")
    if schedule == len(panel):
        return None
    cash = answers["funds"]
    accounts = {name: Account(cash) for name in STRATEGIES}
    rates = market.fx_history()
    first_rate = fx_at(rates, CALENDAR.session_open(session(panel.index[schedule].date())))
    last_rate = None
    month = None
    withdrawal = assessment.get("withdrawal") or {}
    hk_goal = withdrawal.get("amount", 0.) if withdrawal.get("currency") == "HKD" else 0.
    base = {**assessment["constraints"], "cash_floor": assessment.get("base_cash_floor", assessment["constraints"]["cash_floor"]),
            "stock_cap": 0.}
    usd_goal = withdrawal.get("usd_required") or 0.
    settings = drift_settings()
    results = {}
    target = dict(zip(ASSETS, [0., 0., 0., 1.]))
    days = 0
    skipped = 0
    for i in range(schedule, len(panel)):
        stamp = panel.index[i]
        label = session(stamp.date())
        previous = CALENDAR.session_close(CALENDAR.previous_session(label))
        opened = CALENDAR.session_open(label)
        open_fx = fx_at(rates, opened)
        waiting = bool(hk_goal and not open_fx)
        skipped += waiting
        policy = {**base, "cash_required_usd": hk_goal / open_fx if hk_goal and open_fx else usd_goal if not hk_goal else 0.}
        next_month = (stamp.year, stamp.month)
        due = month != next_month
        if due:
            sample = returns.loc[:previous].tail(252)
            if len(sample) < 120:
                continue
            mean, cov = statistics(sample)
            if not waiting:
                month = next_month
        optimization_policy = {**policy, "cash_floor": min(1., max(policy["cash_floor"], policy["cash_required_usd"] / cash))}
        if (due or hk_goal) and not waiting:
            recommendation = solve(mean, cov, optimization_policy)
            target = dict(zip(ASSETS, recommendation if recommendation is not None else [0., 0., 0., 1.]))
        opens = {s: panel.iloc[i][s, "Open"] for s in ASSETS[:-1]}
        closes = {s: panel.iloc[i][s, "Close"] for s in ASSETS[:-1]}
        last_rate = fx_at(rates, stamp)
        closing_policy = {**policy, "cash_required_usd": hk_goal / last_rate if hk_goal and last_rate else
                          usd_goal if not hk_goal else 0.}
        for strategy, account in accounts.items():
            touched = set()
            rule = (0., 0.) if strategy == "scheduled" else settings
            for _ in range(0 if waiting else len(ASSETS) - 1):
                current = account.snapshot(opens)
                amounts = values(current)
                hard = bool(breaches(amounts, policy, cov))
                if hard:
                    options = [(s, "sell", 0.) for s in ASSETS[:-1] if account.shares[s] > 0]
                elif strategy == "scheduled" and not due:
                    break
                else:
                    options = candidates(amounts, target, rule, ASSETS)
                    if strategy == "scheduled":
                        options.sort(key=lambda item: item[1] != "sell")
                for symbol, side, _ in options:
                    if symbol in touched:
                        continue
                    if not hard and strategy == "ridge":
                        forecast = predictions[symbol].get(previous, 0.)
                        if (side == "buy" and forecast < THRESHOLD) or (side == "sell" and forecast > -THRESHOLD):
                            continue
                    price = opens[symbol] * (1 + COST if side == "buy" else 1 - COST)
                    qty, _ = size(current, symbol, side, price, target[symbol], rule, policy, cov, hard)
                    if qty:
                        account.trade(symbol, side, qty, price)
                        touched.add(symbol)
                        break
                else:
                    break
            results[strategy] = account.mark(closes, target, closing_policy, cov)
        days += 1
    if not days:
        return None
    return {"sessions": days, "skipped_fx_sessions": skipped,
            "start": panel.index[schedule].date().isoformat(), "end": panel.index[-1].date().isoformat(),
            "starting_usd": cash, "external_flows_usd": 0.,
            "strategies": {name: {"usd": results[name] / cash - 1,
                                  "hkd": (results[name] * last_rate / (cash * first_rate) - 1) if first_rate and last_rate else None,
                                  "drawdown": account.drawdown, "trades": account.fills,
                                  "turnover": account.notional / cash, "drift": account.drift / days,
                                  "outside_limits": account.outside} for name, account in accounts.items()}}


def convert_allocation_history(points, rates):
    if not points:
        return points
    initial_label = CALENDAR.previous_session(session(points[0]["date"]))
    initial_rate = fx_at(rates, CALENDAR.session_close(initial_label))
    for point in points:
        rate = fx_at(rates, CALENDAR.session_close(session(point["date"])))
        ratio = rate / initial_rate if rate and initial_rate else None
        for series in ("portfolio", "benchmark"):
            point[f"{series}_hkd"] = (1 + point[series]) * ratio - 1 if ratio else None
    return points
