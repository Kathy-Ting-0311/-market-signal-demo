import pandas as pd

from .broker import BrokerError
from .market import CALENDAR, ET, iso, session, session_status
from .risk import assess


def fx_at(rates, timestamp, max_age=pd.Timedelta(days=4)):
    stamp = pd.Timestamp(timestamp)
    pos = rates.index.searchsorted(stamp, side="right") - 1 if not rates.empty else -1
    if pos < 0 or stamp - rates.index[pos] > max_age:
        return None
    return float(rates.iloc[pos])


def withdrawal_assessment(answers, fx, previous=None):
    currency = answers.get("withdrawal_currency", "USD")
    amount = answers.get("withdrawal")
    if currency not in ("USD", "HKD"):
        return {"errors": {"withdrawal": "Choose USD or HKD."}}
    if type(amount) not in (int, float) or not 0 <= amount <= 1e9:
        return {"errors": {"withdrawal": "Enter a valid withdrawal amount."}}
    waiting = amount > 0 and currency == "HKD" and fx["status"] != "fresh"
    rate = fx["rate"] if amount and currency == "HKD" and not waiting else None
    market_at = fx["market_at"] if rate else None
    usd = amount / rate if rate else amount
    if waiting:
        # Retain the last verified conversion until it can be refreshed.
        rate = (previous or {}).get("rate")
        market_at = (previous or {}).get("market_at")
        usd = (previous or {}).get("usd_required")
    scoring = usd if usd is not None else 0.
    funds = answers.get("funds")
    if previous and type(funds) in (int, float) and funds > 0:
        scoring = min(scoring, funds)
    result = assess({**answers, "withdrawal": scoring})
    if "errors" not in result:
        result["withdrawal"] = {"amount": amount, "currency": currency, "usd_required": usd, "rate": rate,
                                "market_at": market_at, "status": "waiting_fx" if waiting else "verified"}
    return result


def flow_adjusted_return(start, end, start_value, end_value, flows):
    duration = (end - start).total_seconds()
    if duration <= 0 or start_value <= 0:
        return None
    # Modified Dietz weights each external flow by its invested fraction of the period.
    capital = start_value + sum((end - timestamp).total_seconds() / duration * amount for timestamp, amount in flows)
    return ((end_value - start_value - sum(amount for _, amount in flows)) / capital) if capital > 0 else None


def account_returns(snapshot, broker, market, fx):
    clock = market.clock()
    label = session(session_status(clock)["ny_date"])
    if "prior_value" not in snapshot or (not market.replay and label.date() != clock.astimezone(ET).date()):
        return {"usd": None, "hkd": None, "pnl_usd": None, "flows": None, "flow_usd": None}
    start = CALENDAR.session_close(CALENDAR.previous_session(label))
    end = pd.Timestamp(clock)
    listed = snapshot.get("flows")
    if listed is None:
        try:
            listed = broker.cash_flows(iso(start), iso(end))
        except (BrokerError, AttributeError):
            return {"usd": None, "hkd": None, "pnl_usd": None, "flows": None, "flow_usd": None}
    usd_flows = []
    assumed_times = False
    for item in listed:
        stamp = pd.Timestamp(item["timestamp"])
        if item.get("date_only") and stamp.date() == end.tz_convert(ET).date():
            stamp = end  # The broker supplied only a date. Assume an end-of-period flow.
            assumed_times = True
        if start < stamp <= end:
            usd_flows.append((stamp, item["amount"]))
    initial, final = snapshot["prior_value"], snapshot["value"]
    flow_usd = sum(amount for _, amount in usd_flows)
    result = {"usd": flow_adjusted_return(start, end, initial, final, usd_flows),
              "pnl_usd": final - initial - flow_usd, "flow_usd": flow_usd,
              "hkd": None, "flows": len(usd_flows), "assumed_flow_times": assumed_times}
    if fx["status"] != "fresh":
        return result
    rates = market.fx_history()
    recent = market.read("HKD=X", "5m")[0]
    rates = pd.concat([rates, recent]).sort_index()
    first_fx = fx_at(rates, start)
    end_fx = fx_at(rates, end)
    flow_fx = [(stamp, amount, fx_at(rates, stamp)) for stamp, amount in usd_flows]
    if first_fx and end_fx and all(rate for _, _, rate in flow_fx):
        result["hkd"] = flow_adjusted_return(start, end, initial * first_fx, final * end_fx,
                                            [(stamp, amount * rate) for stamp, amount, rate in flow_fx])
    return result
