import os
from math import ceil, floor

import numpy as np
from scipy.optimize import minimize_scalar

from .risk import ASSETS, STOCKS, SYMBOLS

EPS = 1e-7
RISK_EPS = .005


def drift_settings():
    settings = (float(os.getenv("TAVRENIQ_DRIFT_ABSOLUTE", ".05")),
                float(os.getenv("TAVRENIQ_DRIFT_RELATIVE", ".25")))
    if not all(0 < value <= 1 for value in settings):
        raise ValueError("Drift settings must be positive fractions no greater than one.")
    return settings


def band(target, settings):
    return min(settings[0], settings[1] * target)


def values(snapshot):
    return {**{asset: 0. for asset in ASSETS}, **{p["symbol"]: p["value"] for p in snapshot["positions"]},
            "USD": snapshot["cash"]}


def weights(amounts):
    total = sum(amounts.values())
    return {key: value / total if total > 0 else 0. for key, value in amounts.items()}


def after_trade(amounts, symbol, side, quantity, price, mark):
    signed = quantity if side == "buy" else -quantity
    return {**amounts, symbol: amounts.get(symbol, 0.) + signed * mark, "USD": amounts["USD"] - signed * price}


def outstanding(snapshot):
    amounts = values(snapshot)
    marks = {p["symbol"]: p["price"] for p in snapshot["positions"]}
    unknown = False
    for order in snapshot["active"]:
        remaining = max(0., order["quantity"] - (order.get("filled_qty") or 0))
        if not remaining and not order["quantity"]:
            unknown = True
        if not remaining:
            continue
        price = order["limit_price"]
        if price <= 0 or order.get("status") in {"pending_submission", "pending_reconciliation"}:
            unknown = True
            continue
        symbol = order["symbol"]
        amounts = after_trade(amounts, symbol, order["side"], remaining, price, marks.get(symbol, price))
    return amounts, unknown


def limits(amounts, policy, cov):
    total = sum(amounts.values())
    equity = sum(value for symbol, value in amounts.items() if symbol not in {"BND", "USD"})
    cash_min = max(policy["cash_floor"] * total, policy.get("cash_required_usd", 0.))
    result = {"Equity ceiling": equity - policy["equity_cap"] * total,
              "Cash floor": cash_min - amounts["USD"]}
    for symbol, value in amounts.items():
        cap = policy.get("asset_caps", {}).get(symbol)
        if cap is None:
            cap = policy["caps"][ASSETS.index(symbol)] if symbol in ASSETS else policy["stock_cap"] if symbol in STOCKS else 0.
        if symbol != "USD":
            result[f"{symbol} position cap"] = value - cap * total
    if cov is not None:
        vector = np.array([amounts.get(s, 0.) for s in policy.get("risk_assets", ASSETS)])
        result["Volatility budget"] = np.sqrt(max(0., vector @ cov @ vector)) - policy["vol_budget"] * total
    return result


def breaches(amounts, policy, cov):
    return [f"{name} breached by ${excess:,.2f}." if name != "Volatility budget"
            else f"{name} exceeded by {excess / sum(amounts.values()):.2%}."
            for name, excess in limits(amounts, policy, cov).items() if excess > RISK_EPS]


def constraint_details(amounts, policy, cov):
    total = sum(amounts.values())
    if total <= 0:
        return []
    details = []
    for label, value in limits(amounts, policy, cov).items():
        if value <= RISK_EPS:
            continue
        code = {"Equity ceiling": "equity", "Cash floor": "cash", "Volatility budget": "volatility"}.get(label, "position")
        details.append({"code": code, "symbol": label.split()[0] if code == "position" else None,
                        "value": round(value / total, 6) if code == "volatility" else round(value, 2)})
    return details


def candidates(amounts, targets, settings, eligible):
    current = weights(amounts)
    result = []
    for asset in dict.fromkeys((*targets, *amounts)):
        if asset == "USD":
            continue
        if asset not in SYMBOLS and asset not in targets:
            continue
        target = targets.get(asset, 0.)
        diff = target - current.get(asset, 0.)
        width = band(target, settings)
        if abs(diff) > width + EPS and (diff < 0 or asset in eligible):
            result.append((asset, "buy" if diff > 0 else "sell", abs(diff) - width))
    return sorted(result, key=lambda item: (item[1] != "buy", -item[2]))


def size(snapshot, symbol, side, price, target, settings, policy, cov, hard):
    amounts = values(snapshot)
    total = sum(amounts.values())
    position = next((p for p in snapshot["positions"] if p["symbol"] == symbol), {})
    mark = position.get("price", price)
    if price <= 0 or mark <= 0 or total <= 0:
        return 0, amounts
    before = limits(amounts, policy, cov)
    gap = target * total - amounts.get(symbol, 0.)
    # The equity denominator changes when the limit differs from the mark.
    step = mark - target * (mark - price)
    if side == "buy":
        maximum = floor(min(snapshot["buying_power"] / price, max(0., gap) / step) + EPS)
    else:
        sellable = max(0., position.get("sellable_quantity", position.get("quantity", 0.)))
        maximum = floor((sellable if hard or target == 0 else min(sellable, max(0., -gap) / step)) + EPS)
    if maximum < 1:
        return 0, amounts

    def projection(q):
        return after_trade(amounts, symbol, side, q, price, mark)

    def violation(q):
        return max(limits(projection(q), policy, cov).values())

    if hard:
        # All dollar constraints are convex along a single trade, so the
        # feasible quantities form an interval. Find its first whole share.
        result = minimize_scalar(violation, bounds=(0, maximum), method="bounded")
        trials = {1, maximum, max(1, floor(result.x)), min(maximum, ceil(result.x))}
        viable = [q for q in trials if violation(q) <= RISK_EPS]
        if viable:
            lo, hi = 1, min(viable)
            while lo < hi:
                mid = (lo + hi) // 2
                if violation(mid) <= RISK_EPS:
                    hi = mid
                else:
                    lo = mid + 1
            return lo, projection(lo)

        def remaining(q):
            return sum(max(0., v) for v in limits(projection(q), policy, cov).values())

        minimum = minimize_scalar(remaining, bounds=(0, maximum), method="bounded").x
        trials.update((max(1, floor(minimum)), min(maximum, ceil(minimum))))
        valid = [q for q in trials if all(v <= max(0., before[key]) + RISK_EPS
                                         for key, v in limits(projection(q), policy, cov).items())]
        if valid:
            best = min(valid, key=lambda q: (remaining(q), q))
            if remaining(best) < remaining(0) - EPS:
                return best, projection(best)
        return 0, amounts

    width = band(target, settings)
    if target == 0 and side == "sell":
        desired = maximum  # Exit every sellable whole share; fractional residue is reported.
    else:
        boundary = target - width if side == "buy" else target + width
        boundary_gap = boundary * total - amounts.get(symbol, 0.)
        desired = max(1, ceil(abs(boundary_gap) / (mark - boundary * (mark - price)) - EPS))
    lo, hi = 0, min(maximum, desired)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if violation(mid) <= RISK_EPS:
            lo = mid
        else:
            hi = mid - 1
    return lo, projection(lo)
