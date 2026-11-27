import numpy as np

from .assets import candidate_policy, eligible
from .market import CALENDAR, completed, iso, now
from .research import TOL, aligned, daily_frames, metrics, solve, statistics
from .risk import ASSETS


class AnalysisError(ValueError):
    pass


def summary(weights, returns):
    mean, cov = statistics(returns)
    path = np.r_[1., (1 + returns.to_numpy() @ weights).cumprod()]
    return {**metrics(weights, mean, cov),
            "weights": {symbol: float(weight) for symbol, weight in zip(returns.columns, weights)},
            "equity": float(sum(w for s, w in zip(returns.columns, weights) if s not in {"USD", "BND"})),
            "drawdown": float((path / np.maximum.accumulate(path) - 1).min())}


def activation_issues(analysis, assessment):
    weights = analysis["custom"]["weights"]
    selected = analysis["accepted"]
    policy = candidate_policy(assessment, selected, tuple(weights))
    issues = [f"{item['symbol']} is an individual stock. Your risk profile permits ETFs and USD cash."
              for item in selected if not eligible(item, assessment)]
    if abs(sum(weights.values()) - 1.) > TOL or min(weights.values()) < -TOL:
        issues.append("Portfolio weights must be nonnegative and sum to 100%.")
    if weights["USD"] < policy["cash_floor"] - TOL:
        issues.append(f"The portfolio falls below the {policy['cash_floor']:.1%} cash floor.")
    if analysis["custom"]["equity"] > policy["equity_cap"] + TOL:
        issues.append(f"The portfolio exceeds the {policy['equity_cap']:.1%} equity cap.")
    if analysis["custom"]["volatility"] > policy["vol_budget"] + TOL:
        issues.append(f"The portfolio exceeds the {policy['vol_budget']:.1%} volatility budget.")
    for (symbol, weight), cap in zip(weights.items(), policy["caps"]):
        if weight > cap + TOL and (cap > 0 or not any(item["symbol"] == symbol for item in selected)):
            issues.append(f"{symbol} exceeds its {cap:.1%} single-asset cap.")
    return issues


def run_analysis(market, assessment, picks, fixed=None, baseline_weights=None, preserve=None):
    if not picks:
        raise AnalysisError("Add at least one candidate to the analysis.")
    if (assessment.get("withdrawal") or {}).get("status") == "waiting_fx":
        raise AnalysisError("Wait for a fresh USD/HKD rate to verify the cash floor.")
    reference = {s: w for s, w in (baseline_weights or {}).items() if s != "USD" and w > TOL}
    frames = daily_frames(market, tuple(dict.fromkeys((*ASSETS[:-1], *reference, *(asset["symbol"] for asset in picks)))))
    accepted, excluded = [], {}
    close = CALENDAR.session_close(completed(market.clock()))
    current = {symbol: frames[symbol] for symbol in dict.fromkeys((*ASSETS[:-1], *reference))}
    base_data = aligned(current)
    if len(base_data) < 120 or base_data.index[-1] != close:
        raise AnalysisError("The active target has insufficient usable history for a comparison through the latest completed session.")
    for asset in picks:
        symbol = asset["symbol"]
        expanded = {**current, symbol: frames[symbol]}
        returns = aligned(expanded)
        if len(returns) < 120 or returns.index[-1] != close:
            excluded[symbol] = "Insufficient usable history. At least 120 aligned daily returns through the latest completed session are required."
            continue
        accepted.append(asset)
        current = expanded
    if fixed and fixed[0] in excluded:
        raise AnalysisError(f"{fixed[0]}: {excluded[fixed[0]]}")
    if preserve and any(preserve.get(symbol, 0) > TOL for symbol in excluded):
        raise AnalysisError("The previous target includes a holding without enough current history.")
    if not accepted:
        raise AnalysisError(" ".join(f"{symbol}: {reason}" for symbol, reason in excluded.items()))
    data = aligned(current).tail(252)
    assets = tuple(dict.fromkeys((*ASSETS[:-1], *(item["symbol"] for item in accepted), "USD")))
    measured = data[list(assets)]
    policy = candidate_policy(assessment, accepted, assets, hypothetical=True)
    mean, cov = statistics(measured)
    if fixed and not preserve:
        symbol, weight = fixed
        ceiling = policy["caps"][assets.index(symbol)]
        if weight > ceiling + TOL:
            raise AnalysisError(f"{symbol} exceeds its {ceiling:.1%} single-asset cap.")
        if weight > policy["equity_cap"] + TOL:
            raise AnalysisError("The fixed weight exceeds the equity exposure cap.")
        if weight + policy["cash_floor"] > 1 + TOL:
            raise AnalysisError("The fixed weight leaves too little room for the required cash floor.")
        least_risk = solve(mean, cov, {**policy, "vol_budget": 100.}, assets=assets, objective_type="min_risk", fixed=fixed)
        if least_risk is not None and metrics(least_risk, mean, cov)["volatility"] > policy["vol_budget"] + TOL:
            raise AnalysisError("Even the lowest-volatility mix at that weight exceeds the volatility budget.")
    chosen = np.array([preserve.get(symbol, 0.) for symbol in assets]) if preserve else solve(mean, cov, policy, assets=assets, fixed=fixed)
    baseline_data = data if baseline_weights else data[list(ASSETS)]
    baseline = (np.array([baseline_weights.get(symbol, 0.) for symbol in baseline_data.columns]) if baseline_weights else
                solve(*statistics(baseline_data), assessment["constraints"]))
    if chosen is None or baseline is None:
        raise AnalysisError("The solver could not verify a feasible allocation under the combined constraints.")
    result = {
        "source": "SIMULATED · REPLAY" if market.replay else "Yahoo Finance · adjusted daily bars",
        "period": [iso(data.index[0]), iso(data.index[-1])], "samples": len(data),
        "baseline": summary(baseline, baseline_data), "custom": summary(chosen, measured),
        "excluded": excluded, "constraints": {**policy, "caps": dict(zip(assets, policy["caps"]))},
        "mean": mean.tolist(), "cov": cov.tolist(), "risk_assets": list(assets), "accepted": accepted,
        "spec": {"picks": accepted, "fixed": fixed},
    }
    result["restrictions"] = activation_issues(result, assessment)
    return result


def activated_report(previous, analysis):
    return {**previous, "generated_at": iso(now()), "source": analysis["source"], "period": analysis["period"],
            "samples": analysis["samples"], "weights": analysis["custom"]["weights"], "recommended": analysis["custom"],
            "mean": analysis["mean"], "cov": analysis["cov"], "risk_assets": analysis["risk_assets"],
            "asset_caps": analysis["constraints"]["caps"], "comparison_baseline": analysis["baseline"],
            "frontier": [], "fallback": None, "custom_spec": analysis["spec"], "target_reason": "custom"}


def public_analysis(analysis):
    return {key: value for key, value in analysis.items() if key not in {"mean", "cov", "spec"}}
