from calendar import monthrange
from datetime import date, timedelta
from threading import Lock
from time import monotonic

import pandas as pd

from .broker import BANK, STARTING, BrokerError
from .market import CALENDAR, ET, REPLAY_DAY, completed, iso, session
from .store import pack, unpack
from .valuation import flow_adjusted_return, fx_at

REPLAY_START = date(2025, 10, 20)
REPLAY_DEPOSIT = date(2025, 11, 25)


def session_flows(flows, start, end):
    included = []
    for flow in flows:
        at = pd.Timestamp(flow["timestamp"])
        if flow.get("date_only"):
            label = session(at.date(), direction="next")
            if label.date() == end.tz_convert(ET).date():
                included.append((end, flow["amount"], False))
        elif start < at <= end:
            included.append((at, flow["amount"], True))
    return included


def record_for(label, equity, flows, rates):
    prior = CALENDAR.previous_session(label)
    start, end = CALENDAR.session_close(prior), CALENDAR.session_close(label)
    begin, finish = equity.get(prior.date()), equity.get(label.date())
    if begin is None or finish is None or flows is None:
        return None
    entries = session_flows(flows, start, end)
    net = sum(amount for _, amount, _ in entries)
    timed = all(known or not amount for _, amount, known in entries)
    usd_return = flow_adjusted_return(start, end, begin, finish, [(at, amount) for at, amount, _ in entries]) if timed else None
    first, last = fx_at(rates, start), fx_at(rates, end)
    hkd_return = None
    if first and last and timed:
        converted = [(at, amount, fx_at(rates, at)) for at, amount, _ in entries]
        if all(rate or not amount for _, amount, rate in converted):
            hkd_return = flow_adjusted_return(start, end, begin * first, finish * last,
                                              [(at, amount * (rate or 0)) for at, amount, rate in converted])
    return {"date": label.date().isoformat(), "close_at": iso(end), "beginning_equity": begin, "ending_equity": finish,
            "net_flows": net, "pnl": round(finish - begin - net, 2), "return_usd": usd_return, "return_hkd": hkd_return,
            "flow_times_known": timed}


class PerformanceHistory:
    def __init__(self, store, market, trading):
        self.store, self.market, self.trading = store, market, trading
        self.cache = {}
        self.lock = Lock()

    def replay_series(self, scope, start, end):
        market = self.market
        frames = {symbol: market.read(symbol, "1d")[0]["Close"] for symbol in STARTING}
        prior = CALENDAR.previous_session(session(REPLAY_DAY))
        prior_close = CALENDAR.session_close(prior)
        cash = BANK - sum(round(STARTING[symbol] * float(frame.loc[prior_close]), 2) for symbol, frame in frames.items())
        equity = {}
        for label in CALENDAR.sessions_in_range(max(start, REPLAY_START), min(end, REPLAY_DAY)):
            day = label.date()
            if day == REPLAY_DAY:
                equity[day] = self.trading.broker.snapshot(scope)["value"]
            else:
                stamp = CALENDAR.session_close(label)
                value = round(cash + sum(STARTING[s] * float(frame.loc[stamp]) for s, frame in frames.items()), 2)
                equity[day] = value - (1000 if day < REPLAY_DEPOSIT else 0)
        deposit_at = CALENDAR.session_open(session(REPLAY_DEPOSIT)) + timedelta(hours=2)
        return equity, [{"timestamp": iso(deposit_at), "amount": 1000}]

    def observe_local(self, scope, snapshot):
        if self.market.replay or self.trading.broker.mode != "local":
            return
        clock = self.market.clock()
        label = completed(clock)
        if label.date() != clock.astimezone(ET).date() or snapshot.get("prior_value") is None:
            return
        close = CALENDAR.session_close(label)
        if any(not p.get("price_at") or not 0 <= (close - pd.Timestamp(p["price_at"])).total_seconds() <= 120
               for p in snapshot["positions"]):
            return
        previous = CALENDAR.previous_session(label)
        equity = {previous.date(): snapshot["prior_value"], label.date(): snapshot["value"]}
        row = record_for(label, equity, [], self.market.fx_history())
        with self.store.connection(write=True) as db:
            db.execute("INSERT OR REPLACE INTO session_snapshots VALUES (?, ?, ?)",
                       (scope, label.date().isoformat(), pack(row)))

    def records(self, scope, start, end, last):
        if start > last:
            return {}, None
        start_label = session(start, direction="next")
        end_label = session(min(end, last))
        if start_label > end_label:
            return {}, None
        prior = CALENDAR.previous_session(start_label)
        broker = self.trading.broker
        if broker.mode == "local" and not self.market.replay:
            with self.store.connection() as db:
                rows = db.execute("SELECT * FROM session_snapshots WHERE scope=? AND session_date BETWEEN ? AND ?",
                                  (scope, start.isoformat(), end.isoformat()))
                return {row["session_date"]: unpack(row["record"]) for row in rows}, None
        if self.market.replay and end_label.date() < REPLAY_START:
            return {}, None
        key = (scope, start, end_label.date())
        with self.lock:
            cached = self.cache.get(key)
            if cached and monotonic() - cached[0] < 25:
                return cached[1], None
            try:
                if self.market.replay:
                    equity, flows = self.replay_series(scope, prior.date(), end_label.date())
                else:
                    equity = broker.equity_history(CALENDAR.session_close(prior), CALENDAR.session_close(end_label))
                    flows = broker.cash_flows(iso(CALENDAR.session_close(prior)), iso(CALENDAR.session_close(end_label)))
                rates = self.market.fx_history()
                records = {}
                for label in CALENDAR.sessions_in_range(start_label, end_label):
                    record = record_for(label, equity, flows, rates)
                    if record:
                        records[label.date().isoformat()] = record
                if len(self.cache) >= 24:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = (monotonic(), records)
                return records, None
            except (BrokerError, AttributeError, ValueError):
                return {}, "Equity history or external cash activity could not be verified."

    def month(self, scope, year, month):
        clock = self.market.clock()
        current = clock.astimezone(ET).date()
        last = completed(clock).date()
        start = date(year, month, 1)
        end = date(year, month, monthrange(year, month)[1])
        rows, note = self.records(scope, start, end, last)
        days = []
        for number in range(1, end.day + 1):
            day = date(year, month, number)
            key = day.isoformat()
            if not CALENDAR.is_session(day):
                status = "closed"
            elif day > current or day > last:
                status = "pending"
            else:
                status = "recorded" if key in rows else "missing"
            days.append({"date": key, "status": status, "record": rows.get(key)})
        return {"month": start.strftime("%Y-%m"), "days": days, "mode": self.trading.broker.mode,
                "replay": self.market.replay, "note": note}

    def cumulative(self, scope):
        last = completed(self.market.clock()).date()
        rows, note = self.records(scope, max(REPLAY_START, last - timedelta(days=366)) if self.market.replay
                                  else last - timedelta(days=366), last, last)
        if not rows:
            return {"amount_usd": None, "from": None, "through": None, "note": note}
        latest = session(max(rows))
        label = latest
        pnl = 0.
        while label.date().isoformat() in rows:
            pnl += rows[label.date().isoformat()]["pnl"]
            label = CALENDAR.previous_session(label)
        return {"amount_usd": round(pnl, 2), "from": label.date().isoformat(), "through": latest.date().isoformat(),
                "note": note}
