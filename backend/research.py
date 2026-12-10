from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .market import CALENDAR, completed, forecast_window, iso, now, session
from .risk import ASSETS, SYMBOLS

ANNUAL = 252
BENCHMARK = np.array([.45, .20, .30, .05])
CASH = np.array([0., 0., 0., 1.])
TOL = 1e-7
COST = .0005 + .0005  # 5 bps transaction cost and 5 bps slippage per side
THRESHOLD = .003
FEATURES = ("r1", "r5", "r20", "distance", "volatility", "relative_volume")


def statistics(returns):
    return returns.mean().to_numpy() * ANNUAL, returns.cov().to_numpy() * ANNUAL


def metrics(weights, mean, cov):
    return {"return": float(weights @ mean), "volatility": float(np.sqrt(max(0., weights @ cov @ weights)))}


def solve(mean, cov, policy, goal=None, objective_type="preference", assets=ASSETS, fixed=None):
    cash_index = assets.index("USD")
    equity = np.array([float(asset not in {"BND", "USD"}) for asset in assets])
    lower = np.zeros(len(assets))
    lower[cash_index] = policy["cash_floor"]
    upper = np.array(policy["caps"], dtype=float)
    if fixed:
        index = assets.index(fixed[0])
        if fixed[1] > upper[index] + TOL:
            return None
        lower[index] = upper[index] = fixed[1]
    if lower.sum() > 1 + TOL or lower @ equity > policy["equity_cap"] + TOL:
        return None
    initial = lower.copy()
    initial[cash_index] += 1 - initial.sum()
    equity_cap = policy["equity_cap"]
    vol_sq = policy["vol_budget"] ** 2
    constraints = [
        {"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda _w: np.ones(len(assets))},
        {"type": "ineq", "fun": lambda w: equity_cap - w @ equity, "jac": lambda _w: -equity},
        {"type": "ineq", "fun": lambda w: vol_sq - w @ cov @ w, "jac": lambda w: -2 * cov @ w},
    ]
    if goal is not None:
        constraints.append({"type": "ineq", "fun": lambda w: w @ mean - goal, "jac": lambda _w: mean})

    variance_factor, return_factor = {"preference": (3, 1), "min_risk": (1, 0), "max_return": (0, 1)}[objective_type]
    result = minimize(lambda w: variance_factor * (w @ cov @ w) - return_factor * (w @ mean),
                      initial, jac=lambda w: 2 * variance_factor * (cov @ w) - return_factor * mean,
                      method="SLSQP", bounds=list(zip(lower, upper)), constraints=constraints,
                      options={"ftol": 1e-11, "maxiter": 150})
    w = np.clip(result.x, lower, upper)
    w[cash_index] += 1 - w.sum()
    valid = (result.success and np.isfinite(w).all() and (w >= lower - TOL).all()
             and (w <= upper + TOL).all() and abs(w.sum() - 1) <= TOL
             and w @ equity <= equity_cap + TOL and w @ cov @ w <= vol_sq + TOL
             and (goal is None or w @ mean >= goal - TOL))
    if not valid:
        return None
    if w[cash_index] < lower[cash_index]:
        deficit = lower[cash_index] - w[cash_index]
        for index in np.argsort(w - lower)[::-1]:
            if index != cash_index and w[index] - lower[index] >= deficit:
                w[index] -= deficit
                w[cash_index] += deficit
                break
    return w


def aligned(frames):
    closes = [frame["Close"].rename(symbol) for symbol, frame in frames.items() if not frame.empty]
    if not closes or len(closes) != len(frames):
        return pd.DataFrame()
    prices = pd.concat(closes, axis=1, join="inner").dropna().sort_index()
    if prices.empty:
        return pd.DataFrame()
    # Preserve missing sessions so a multiday jump never counts as a one-day return.
    labels = CALENDAR.sessions_in_range(prices.index[0].date(), prices.index[-1].date())
    expected = pd.DatetimeIndex([CALENDAR.session_close(label) for label in labels])
    returns = prices.reindex(expected).pct_change(fill_method=None).dropna()
    return returns.assign(USD=0.)


def allocation(market, policy):
    frames = daily_frames(market, ASSETS[:-1])
    returns = aligned(frames)
    recent = returns.tail(252)
    fresh = not returns.empty and returns.index[-1] == CALENDAR.session_close(completed(market.clock()))
    report = {
        "source": "SIMULATED · REPLAY" if market.replay else "Yahoo Finance adjusted daily OHLC",
        "generated_at": iso(now()),
        "samples": len(recent),
        "period": [iso(recent.index[0]), iso(recent.index[-1])] if len(recent) else None,
        "frontier": [], "backtest": [], "recommended": None, "mean": None, "cov": None,
        "fallback": None, "benchmark_weights": dict(zip(ASSETS, BENCHMARK)),
    }
    target = CASH
    if len(recent) < 120 or not fresh:
        report["fallback"] = ("At least 120 aligned completed daily returns are required." if len(recent) < 120
                              else "The latest complete exchange session is missing from the aligned data.")
    else:
        mean, cov = statistics(recent)
        chosen = solve(mean, cov, policy)
        if chosen is None:
            report["fallback"] = "The numerical optimizer could not verify a feasible recommendation."
        else:
            target = chosen
            max_return = solve(mean, cov, policy, objective_type="max_return")
            ceiling = max(float(target @ mean), float(max_return @ mean) if max_return is not None else 0.)
            for goal in np.linspace(0., ceiling, 15):
                point = solve(mean, cov, policy, goal=goal, objective_type="min_risk")
                if point is not None:
                    report["frontier"].append(metrics(point, mean, cov))
            report["mean"] = mean.tolist()
            report["cov"] = cov.tolist()
            report["recommended"] = metrics(target, mean, cov)
            report["backtest"] = portfolio_backtest(returns, policy)
    report["weights"] = dict(zip(ASSETS, target))
    return report


def current_estimate(market, report, rows):
    if report["cov"] is None:
        return None
    weights = {row["symbol"]: row["current"] for row in rows}
    measured = report.get("risk_assets", ASSETS)
    extras = [symbol for symbol, weight in weights.items() if symbol not in measured and abs(weight) > 1e-7]
    if abs(sum(weights.values()) - 1) >= .001 or any(symbol not in SYMBOLS for symbol in extras):
        return None
    if not extras:
        return metrics(np.array([weights.get(symbol, 0.) for symbol in measured]), np.array(report["mean"]), np.array(report["cov"]))
    frames = daily_frames(market, (*(s for s in measured if s != "USD"), *extras))
    returns = aligned(frames)
    if returns.empty:
        return None
    returns = returns.loc[report["period"][0]:report["period"][1]]
    if len(returns) < 120 or iso(returns.index[-1]) != report["period"][1]:
        return None
    return metrics(np.array([weights.get(symbol, 0.) for symbol in returns.columns]), *statistics(returns))


def portfolio_backtest(returns, policy):
    strategy = 1.
    benchmark = 1.
    peak = peak_benchmark = 1.
    weights = CASH.copy()
    fixed = BENCHMARK.copy()
    points = []
    last_month = None
    for i in range(max(121, len(returns) - 252), len(returns)):
        day = returns.index[i]
        month = (day.year, day.month)
        if month != last_month:
            # Use through t-2. The preceding close can then execute the allocation
            # before earning today's close-to-close return.
            mean, cov = statistics(returns.iloc[max(0, i - 253):i - 1])
            chosen = solve(mean, cov, policy)
            weights = chosen if chosen is not None else CASH.copy()
            last_month = month
        moves = 1 + returns.iloc[i].to_numpy()
        strategy *= weights @ moves
        benchmark *= fixed @ moves
        weights = weights * moves / (weights @ moves)
        peak, peak_benchmark = max(peak, strategy), max(peak_benchmark, benchmark)
        points.append({"date": day.date().isoformat(), "portfolio": strategy - 1, "benchmark": benchmark - 1,
                       "drawdown": strategy / peak - 1, "benchmark_drawdown": benchmark / peak_benchmark - 1})
    return points


def simulate_projection(weights, mean, cov, assets=None, paths=1000, steps=252, seed=17, start=100.):
    """Forward Monte Carlo fan for a target allocation.

    Uses the allocation's annualized mean and covariance to sample a
    log-normal portfolio path. USD carries zero mean, volatility and
    covariance in the model, so cash simply dampens the drift and noise.
    `start` is the value the paths grow from, 100 by default for an index.
    """
    if mean is None or cov is None:
        return None
    start = float(start)
    symbols = list(assets) if assets else list(weights)
    try:
        w = np.asarray([float(weights.get(s, 0.)) for s in symbols], dtype=float)
        mu = np.asarray(mean, dtype=float)
        sigma = np.asarray(cov, dtype=float)
    except (TypeError, ValueError):
        return None
    if w.size != mu.size or sigma.shape != (mu.size, mu.size):
        return None
    if abs(float(w.sum()) - 1.) > 1e-6 or bool((w < -1e-9).any()):
        return None
    port_mu = float(w @ mu)
    port_var = float(w @ sigma @ w)
    if not np.isfinite(port_mu) or not np.isfinite(port_var) or port_var < 0:
        return None
    vol = float(np.sqrt(max(0., port_var)))
    dt = 1. / ANNUAL
    drift = (port_mu - .5 * port_var) * dt
    diffuse = vol * np.sqrt(dt)
    rng = np.random.default_rng(seed)
    log_returns = drift + diffuse * rng.standard_normal((paths, steps))
    values = np.column_stack([np.full(paths, start), start * np.exp(np.cumsum(log_returns, axis=1))])

    stride = max(1, steps // 12)

    def fan_point(day):
        col = values[:, day]
        return {"day": day, "median": float(np.percentile(col, 50)), "p05": float(np.percentile(col, 5)),
                "p25": float(np.percentile(col, 25)), "p75": float(np.percentile(col, 75)),
                "p95": float(np.percentile(col, 95))}

    fan = [fan_point(day) for day in range(0, steps + 1, stride)]
    if fan[-1]["day"] != steps:
        fan.append(fan_point(steps))

    returns = values[:, -1] / start - 1.
    p01, p05 = float(np.percentile(returns, 1)), float(np.percentile(returns, 5))
    tail = returns[returns <= p05]
    lo, hi = float(np.percentile(returns, 1)), float(np.percentile(returns, 99))
    if not hi > lo:
        hi = lo + 1e-6
    counts, edges = np.histogram(returns, bins=24, range=(lo, hi))
    return {
        "horizon_days": steps, "paths": paths, "start": start,
        "annual": {"mean": float(returns.mean()), "median": float(np.percentile(returns, 50)),
                   "p05": p05, "p95": float(np.percentile(returns, 95)), "volatility": vol},
        "risk": {"var_95": -p05, "var_99": -p01,
                 "es_95": float(-tail.mean()) if tail.size else -p05},
        "fan": fan,
        "histogram": {"edges": [float(e) for e in edges], "counts": [int(c) for c in counts]},
    }


def model_data(frame):
    if frame.empty:
        return pd.DataFrame()
    labels = CALENDAR.sessions_in_range(frame.index[0].date(), frame.index[-1].date())
    expected = pd.DatetimeIndex([CALENDAR.session_close(label) for label in labels])
    frame = frame.reindex(expected)
    close = frame.Close
    returns = close.pct_change(fill_method=None)
    return pd.DataFrame({
        "r1": returns, "r5": close.pct_change(5, fill_method=None), "r20": close.pct_change(20, fill_method=None),
        "distance": close / close.rolling(20).mean() - 1, "volatility": returns.rolling(20).std(),
        "relative_volume": frame.Volume / frame.Volume.rolling(20).mean() - 1,
        "actual": close.shift(-3) / frame.Open.shift(-1) - 1,
        "end": pd.Series(frame.index, index=frame.index).shift(-3),
    }).replace([np.inf, -np.inf], np.nan)


def chronological_splits(data):
    # Split on the original session timeline, including temporarily missing rows.
    boundaries = [data.index[int(len(data) * fraction)] for fraction in (.6, .8)]
    labeled = data.dropna()
    train = labeled[(labeled.index < boundaries[0]) & (labeled.end < boundaries[0])]
    validation = labeled[(labeled.index >= boundaries[0]) & (labeled.end < boundaries[1])]
    test = labeled[labeled.index >= boundaries[1]]
    return train, validation, test, boundaries


def fit_ridge(train, validation):
    columns = list(FEATURES)
    candidates = [make_pipeline(StandardScaler(), Ridge(alpha=alpha)).fit(train[columns], train.actual)
                  for alpha in (.1, 1., 10., 100.)]
    return min(candidates, key=lambda model: np.abs(model.predict(validation[columns]) - validation.actual).mean())


def execution_metrics(frame, test, predictions):
    # Long-only and unlevered. Sell and Wait signals leave idle cash. Open
    # positions run to their planned exit. Later signals cannot overlap them.
    entries = {frame.index[frame.index.get_loc(day) + 1]: frame.index[frame.index.get_loc(day) + 3]
               for day, predicted in zip(test.index, predictions) if predicted >= THRESHOLD}
    first = frame.index[frame.index.get_loc(test.index[0]) + 1]
    holding = frame.loc[first:test.end.iloc[-1]]
    cash = benchmark_cash = 1.
    shares = 0.
    benchmark_shares = (1 - COST) / holding.Open.iloc[0]
    last = holding.index[-1]
    exit_day = None
    peak = benchmark_peak = 1.
    worst = benchmark_worst = 0.
    trades = 0
    for day, bar in holding.iterrows():
        if day in entries and exit_day is None:
            shares, cash = cash * (1 - COST) / bar.Open, 0.
            exit_day = entries[day]
        if day == exit_day:
            cash, shares = shares * bar.Close * (1 - COST), 0.
            trades += 1
            exit_day = None
        value = cash + shares * bar.Close
        benchmark_cash = benchmark_shares * bar.Close * (1 - COST if day == last else 1)
        peak, benchmark_peak = max(peak, value), max(benchmark_peak, benchmark_cash)
        worst = min(worst, value / peak - 1)
        benchmark_worst = min(benchmark_worst, benchmark_cash / benchmark_peak - 1)
    return {"strategy_return": cash - 1, "strategy_drawdown": worst, "strategy_trades": trades,
            "hold_return": benchmark_cash - 1, "hold_drawdown": benchmark_worst, "hold_trades": 1}


def daily_frames(market, symbols):
    with ThreadPoolExecutor(max_workers=len(symbols)) as pool:
        return dict(zip(symbols, pool.map(lambda symbol: market.read(symbol, "1d")[0], symbols)))


def train_signal(symbol, frame, clock, generated=None):
    data = model_data(frame)
    record = {"symbol": symbol, "action": "Wait", "predicted": None, "threshold": THRESHOLD,
              "generated_at": iso(generated or now()), "data_at": None, "status": "insufficient", "backtest": None}
    if data.empty:
        return record
    last = data.index[-1]
    record["data_at"] = iso(last)
    if len(data) < 180:
        return record
    if last != CALENDAR.session_close(completed(clock)):
        return {**record, "status": "stale"}
    if data.iloc[-1][list(FEATURES)].isna().any():
        return record
    train, validation, test, boundaries = chronological_splits(data)
    if min(len(train), len(validation), len(test)) < 20:
        return record
    features = list(FEATURES)
    model = fit_ridge(train, validation)
    forecasts = model.predict(test[features])
    quote_frame = frame.reindex(data.index)
    if quote_frame.loc[test.index[0]:test.end.iloc[-1], ["Open", "Close"]].isna().any().any():
        return record
    observed = test.actual.to_numpy()
    prediction = float(model.predict(data[features].tail(1))[0])
    timing = forecast_window(session(last.date()))
    return {
        **record, **timing, "status": "ready", "predicted": prediction,
        "action": "Buy" if prediction >= THRESHOLD else "Sell" if prediction <= -THRESHOLD else "Wait",
        "backtest": {
            "samples": len(test), "train_samples": len(train), "validation_samples": len(validation),
            "validation_start": iso(boundaries[0]), "test_start": iso(boundaries[1]),
            "alpha": model[-1].alpha, "mae": float(np.abs(forecasts - observed).mean()),
            "zero_mae": float(np.abs(observed).mean()),
            "direction": float((np.sign(forecasts) == np.sign(observed)).mean()),
            "always_up": float((observed > 0).mean()), **execution_metrics(quote_frame, test, forecasts),
        },
    }


def update_signals(market, symbols=SYMBOLS):
    frames = daily_frames(market, symbols)
    clock = market.clock()
    generated = now()
    return [train_signal(symbol, frames[symbol], clock, generated) for symbol in symbols]
