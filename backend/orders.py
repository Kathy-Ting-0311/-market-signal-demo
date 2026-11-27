from datetime import timedelta
from math import ceil, floor
from uuid import uuid4

import numpy as np
from fastapi import HTTPException

from .broker import ACTIVE, FINAL, MODES, BrokerError, Rejected
from .market import iso, is_open, now
from .notifications import Notifications, filled_key, invalidate, mark_read, order_payload, plan_events, publish
from .stream import timestamp
from .rebalance import EPS, band, breaches, candidates, constraint_details, drift_settings, limits, outstanding, size, values, weights
from .risk import ASSETS, SYMBOLS
from .store import pack, unpack

ACTIVE_SQL = "('pending_submission','pending_reconciliation','open','partially_filled')"


def allocation_view(snapshot, report=None, draft=None, settings=None):
    current = weights(values(snapshot))
    pending, unknown = outstanding(snapshot)
    projected = weights(pending)
    target = report["weights"] if report else {}
    post = draft["post_trade"] if draft else {}
    return [{"symbol": s, "current": current.get(s, 0.), "target": target.get(s, 0.) if report else None,
             "target_amount": target.get(s, 0.) * sum(values(snapshot).values()) if report else None,
             "gap": target.get(s, 0.) - current.get(s, 0.) if report else None,
             "tolerance": band(target.get(s, 0.), settings or drift_settings()) if report and s != "USD" else None,
             "after_outstanding": None if unknown else projected.get(s, 0.),
             "post_trade": post.get(s)} for s in dict.fromkeys((*ASSETS, *target, *current, *projected))]


def trade_policy(assessment, report):
    return {**assessment["constraints"], "stock_cap": assessment["stock_cap"],
            "asset_caps": report.get("asset_caps", {}), "risk_assets": report.get("risk_assets", ASSETS),
            "cash_floor": assessment.get("base_cash_floor", assessment["constraints"]["cash_floor"]),
            "cash_required_usd": (assessment.get("withdrawal") or {}).get("usd_required") or 0.}


class Trading:
    def __init__(self, store, broker, market):
        self.store, self.broker, self.market = store, broker, market
        self.notifications = Notifications(store, broker.mode)
        self.holdings = {}

    def snapshot(self, scope):
        try:
            snapshot = self.broker.snapshot(scope)
            self.holdings[scope] = {p["symbol"] for p in snapshot["positions"] if p["quantity"]}
            with self.store.connection() as db:
                local = db.execute(f"SELECT broker_record FROM orders WHERE scope=? AND status IN {ACTIVE_SQL}", (scope,)).fetchall()
            known = {order["client_order_id"] for order in snapshot["active"]}
            for row in local:
                order = unpack(row[0])
                if order["client_order_id"] not in known:
                    # The broker snapshot did not confirm this order as open.
                    snapshot["active"].append({**order, "status": "pending_reconciliation"})
            return snapshot
        except BrokerError as exc:
            raise HTTPException(503, str(exc)) from exc

    @staticmethod
    def ledger_version(db, scope):
        row = db.execute("SELECT broker_record FROM orders WHERE scope=? ORDER BY rowid DESC LIMIT 1", (scope,)).fetchone()
        return row[0] if row else None

    def version(self, scope):
        with self.store.connection() as db:
            return self.ledger_version(db, scope)

    def current_draft(self, scope, allocation_id):
        with self.store.connection() as db:
            row = db.execute("""SELECT d.details FROM drafts d WHERE d.scope=? AND d.allocation_id=?
                                AND d.expires_at>? AND d.rowid=(SELECT MAX(rowid) FROM drafts WHERE scope=?)
                                AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.draft_id=d.id)
                                AND NOT EXISTS (SELECT 1 FROM draft_invalidations i WHERE i.draft_id=d.id)""",
                             (scope, allocation_id, iso(now()), scope)).fetchone()
        return unpack(row["details"]) if row else None

    def save_review(self, scope, allocation_id, version, details, review):
        with self.store.connection(write=True) as db:
            latest = db.execute("SELECT MAX(id) FROM allocations WHERE scope=?", (scope,)).fetchone()[0]
            if latest != allocation_id or self.ledger_version(db, scope) != version:
                raise HTTPException(409, "Account or allocation changed. Refresh the rebalancing review.")
            if details and db.execute("SELECT 1 FROM shock_episodes WHERE scope=? AND symbol=?", (scope, details["symbol"])).fetchone():
                raise HTTPException(409, "Market Shock Mode changed the preview. Refresh the rebalancing plan.")
            last = db.execute("""SELECT d.* FROM drafts d WHERE d.scope=? AND d.rowid=(
                                SELECT MAX(rowid) FROM drafts WHERE scope=?)
                                AND NOT EXISTS (SELECT 1 FROM approvals WHERE draft_id=d.id)
                                AND NOT EXISTS (SELECT 1 FROM draft_invalidations WHERE draft_id=d.id)""",
                              (scope, scope)).fetchone()
            if last and details and last["allocation_id"] == allocation_id and last["expires_at"] > iso(now()):
                previous = unpack(last["details"])
                fields = ("symbol", "side", "quantity", "limit_price", "trigger", "mode", "account", "withdrawal_usd", "settings")
                if all(previous.get(key) == details[key] for key in fields):
                    details.update(id=previous["id"], expires_at=previous["expires_at"])
                    db.execute("UPDATE drafts SET details=? WHERE id=?", (pack(details), previous["id"]))
                    plan_events(db, scope, self.broker.mode, review, details)
                    return details
            if last:
                cause = ("expired" if last["expires_at"] <= iso(now()) else
                         "allocation_changed" if last["allocation_id"] != allocation_id else
                         "replaced" if details else "conditions_changed")
                invalidate(db, scope, self.broker.mode, last, cause, details)
            if details:
                db.execute("INSERT INTO drafts VALUES (?, ?, ?, ?, ?)",
                           (details["id"], scope, allocation_id, details["expires_at"], pack(details)))
            plan_events(db, scope, self.broker.mode, review, details)
        return details

    def plan(self, scope, allocation_id, report, assessment, signals, snapshot=None, version=None):
        if snapshot is None:
            version = self.version(scope)
            snapshot = self.snapshot(scope)
        policy = trade_policy(assessment, report)
        cov = np.asarray(report["cov"]) if report["cov"] is not None else None
        settings = drift_settings()
        actual = values(snapshot)
        pending, unknown = outstanding(snapshot)
        current_breaches = breaches(actual, policy, cov) if sum(actual.values()) > 0 else []
        projected_breaches = breaches(pending, policy, cov) if not unknown and sum(pending.values()) > 0 else []
        hard = bool(projected_breaches)
        current_constraints = constraint_details(actual, policy, cov)
        if not self.market.replay:
            self.notifications.session_shocks(scope, self.market.clock())
        shock_symbols = self.notifications.watch_symbols(scope)
        withdrawal = assessment.get("withdrawal") or {}
        target_reason = report.get("target_reason")
        cash_requirement = max(policy["cash_floor"] * sum(actual.values()), policy["cash_required_usd"])

        def finish(status, message, details=None):
            constraints = {"current": current_constraints, "status": status}
            draft = self.save_review(scope, allocation_id, version, details, constraints)
            return {"draft": draft, "status": status, "message": message, "breaches": current_breaches,
                    "projected_breaches": None if unknown else projected_breaches,
                    "allocation": allocation_view(snapshot, report, draft, settings), "target_version": allocation_id,
                    "outstanding": snapshot["active"], "withdrawal": withdrawal, "cash_required_usd": cash_requirement,
                    "target_reason": target_reason, "constraints_review": constraints,
                    "shock_symbols": sorted(shock_symbols)}

        if withdrawal.get("status") == "waiting_fx":
            return finish("waiting_fx", "Waiting for a fresh USD/HKD rate to verify the cash requirement.")
        if snapshot.get("blocked") or sum(actual.values()) <= 0:
            return finish("blocked", "The brokerage account is blocked or has no usable equity.")
        if any(p["quantity"] < 0 for p in snapshot["positions"]):
            return finish("blocked", "The account has short positions. Rebalancing requires a long-only account.")
        if snapshot["active"]:
            message = ("Outstanding orders are projected to restore compliance. Review will resume after the broker confirms the fill."
                       if current_breaches and not projected_breaches and not unknown else
                       "Wait for the outstanding order and updated buying power. Projections use remaining quantities only."
                       if not unknown else "Waiting for the broker to confirm an outstanding order. Its remaining fill cannot be projected.")
            return finish("pending", message)
        if report["fallback"] and not hard:
            return finish("blocked", "Waiting for sufficient market data to generate a model allocation.")

        targets = report["weights"]
        permitted = {*assessment["eligible"], *targets}
        choices = ([(p["symbol"], "sell", 0.) for p in snapshot["positions"] if p["symbol"] in {*SYMBOLS, *targets, *report.get("exit_symbols", [])}]
                   if hard else candidates(actual, targets, settings, permitted))
        if not choices:
            return finish("hard_breach" if hard else "within_range",
                          "No supported holding can restore the hard limit." if hard else
                          "The portfolio is within its tolerance bands. No trade is proposed.")
        proposals = []
        missing_quote = False
        for symbol, side, drift in choices:
            if symbol in shock_symbols:
                continue
            try:
                quote = self.broker.quote(symbol, side)
            except BrokerError:
                quote = None
            if not quote and not is_open(self.market.execution_clock()):
                quote = self.market.reference(symbol)
            if not quote:
                missing_quote = True
                continue
            price = (ceil(quote["price"] * 100 - EPS) if side == "buy" else floor(quote["price"] * 100 + EPS)) / 100
            quantity, after = size(snapshot, symbol, side, price, targets.get(symbol, 0.), settings, policy, cov, hard)
            if quantity:
                remaining = breaches(after, policy, cov)
                signal = signals.get(symbol, {})
                aligned = signal.get("status") == "ready" and signal.get("action", "").lower() == side
                proposals.append((symbol, side, quote, price, quantity, after, remaining, aligned, drift))
        if not proposals:
            reason = ("A usable price is unavailable for at least one affected asset." if missing_quote else
                      "Whole-share sizing, sellable shares or the cash reserve prevent an eligible trade.")
            return finish("market_shock" if any(symbol in shock_symbols for symbol, _, _ in choices) else
                          "hard_breach" if hard else "blocked", reason)
        if hard:
            proposals.sort(key=lambda item: (sum(max(0., v) for v in limits(item[5], policy, cov).values()) if item[6] else 0.,
                                             item[3] * item[4]))
        else:
            # Spend available surplus cash first. Timing ranks otherwise comparable reviews.
            proposals.sort(key=lambda item: (item[1] != "buy", not item[7], -item[8]))
        symbol, side, quote, price, quantity, after, remaining, aligned, _ = proposals[0]
        trigger = ("hard_limit" if hard else "zero_target_exit" if targets.get(symbol, 0.) == 0 else
                   "cash_available" if side == "buy" and actual["USD"] > targets.get("USD", 0.) * sum(actual.values()) else
                   "routine_drift")
        status = "hard_breach" if hard else "ready" if aligned else "waiting_signal"
        reason = ("Hard limit review. " + " ".join(projected_breaches) if hard else
                  "Exit sellable whole shares of a zero-target holding." if trigger == "zero_target_exit" else
                  "Use available cash for an underweight holding." if trigger == "cash_available" else
                  "Adjust a holding outside its tolerance band.")
        projected_constraints = constraint_details(after, policy, cov)
        before_cash = max(0., limits(actual, policy, cov)["Cash floor"])
        after_cash = max(0., limits(after, policy, cov)["Cash floor"])
        depends_on_income = side == "sell" and any(choice[1] == "buy" for choice in
                                                  candidates(actual, targets, settings, permitted))
        notes = []
        if remaining:
            notes.append("A single eligible whole-share leg cannot clear every limit. Recheck after the fill.")
        if depends_on_income:
            notes.append("Any dependent purchase requires confirmed fills and updated buying power.")
        dependency = " ".join(notes) or None
        draft = {"id": uuid4().hex, "symbol": symbol, "side": side, "quantity": quantity, "limit_price": price,
                 "time_in_force": "day", "account": snapshot["account"], "mode": self.broker.mode,
                 "mode_label": MODES[self.broker.mode], "quote": quote, "expires_at": iso(now() + timedelta(minutes=10)),
                 "estimated_amount": round(quantity * price, 2), "reason": reason, "trigger": trigger, "review_status": status,
                 "post_trade": weights(after), "remaining_breaches": remaining, "target_version": allocation_id,
                 "withdrawal_usd": withdrawal.get("usd_required"), "settings": list(settings), "dependency": dependency,
                 "constraints_review": {"current": current_constraints, "remaining": projected_constraints,
                                        "cash_before": round(before_cash, 2), "cash_after": round(after_cash, 2),
                                        "wait_for_proceeds": depends_on_income}}
        return finish(status, reason, draft)

    def stored_order(self, scope, client_id):
        with self.store.connection() as db:
            row = db.execute("SELECT broker_record FROM orders WHERE scope=? AND client_order_id=?", (scope, client_id)).fetchone()
        return unpack(row["broker_record"]) if row else None

    def set_status(self, scope, record, updates):
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT broker_record FROM orders WHERE scope=? AND client_order_id=?",
                             (scope, record["client_order_id"])).fetchone()
            latest = unpack(row["broker_record"])
            if latest["status"] in FINAL:
                return latest
            status = updates["status"]
            if status == "pending_reconciliation" and latest["status"] not in {"pending_submission", "pending_reconciliation"}:
                return latest
            if (updates.get("filled_qty") or 0) < (latest.get("filled_qty") or 0):
                return latest
            latest.update(updates)
            if status not in {"pending_submission", "pending_reconciliation", "rejected"}:
                latest.pop("message", None)
            db.execute("UPDATE orders SET brokerage_id=?, status=?, broker_record=? WHERE scope=? AND client_order_id=?",
                       (latest.get("brokerage_id"), status, pack(latest), scope, record["client_order_id"]))
            reference = latest.get("brokerage_id")
            if status == "filled" and reference and latest.get("filled_qty", 0) > 0 and latest.get("filled_avg_price") is not None:
                db.execute("""INSERT OR IGNORE INTO fill_notifications(scope, brokerage_id, client_order_id, created_at)
                              VALUES (?, ?, ?, ?)""", (scope, reference, latest["client_order_id"], iso(now())))
                publish(db, scope, self.broker.mode, filled_key(reference), "order_filled", order_payload(latest))
            elif status in {"partially_filled", "rejected", "pending_reconciliation"}:
                kind = {"partially_filled": "order_partial", "rejected": "order_rejected",
                        "pending_reconciliation": "order_reconciling"}[status]
                publish(db, scope, self.broker.mode, f"{kind}:{latest['client_order_id']}", kind, order_payload(latest))
            return latest

    def reconcile(self, scope, record):
        if record["status"] not in ACTIVE:
            return record
        if record["status"] == "pending_submission" and iso(now() - timedelta(seconds=16)) < record["approved_at"]:
            return record
        try:
            result = self.broker.lookup(record, record)
        except BrokerError:
            result = None
        if result:
            return self.set_status(scope, record, result)
        if record["status"] == "pending_submission":
            return self.set_status(scope, record, {"status": "pending_reconciliation"})
        return record

    def orders(self, scope):
        with self.store.connection() as db:
            rows = db.execute("SELECT broker_record FROM orders WHERE scope=? ORDER BY rowid DESC", (scope,)).fetchall()
        records = [unpack(row["broker_record"]) for row in rows]
        return [self.reconcile(scope, record) if record["status"] in ACTIVE else record for record in records]

    def fill_notifications(self, scope):
        with self.store.connection() as db:
            rows = db.execute("""SELECT n.*, o.broker_record FROM fill_notifications n JOIN orders o
                                 ON n.client_order_id=o.client_order_id AND n.scope=o.scope
                                 WHERE n.scope=? AND (n.read_at IS NULL OR (n.position_qty IS NULL AND n.created_at>=?))
                                 ORDER BY n.created_at, n.rowid""",
                              (scope, iso(now() - timedelta(days=7)))).fetchall()
        items = [{**unpack(row["broker_record"]), "position_qty": row["position_qty"]} for row in rows]
        if any(item["position_qty"] is None for item in items):
            try:
                snapshot = self.snapshot(scope)
            except HTTPException:
                snapshot = None
            if snapshot:
                quantities = {position["symbol"]: position["quantity"] for position in snapshot["positions"]}
                for item in items:
                    if item["position_qty"] is not None:
                        continue
                    qty = quantities.get(item["symbol"], 0.)
                    prior = item.get("position_before")
                    expected = prior + (1 if item["side"] == "buy" else -1) * item["filled_qty"] if prior is not None else None
                    # A newer fill can legitimately supersede an earlier expected quantity.
                    newer = any(other["symbol"] == item["symbol"] and
                                (other.get("filled_at") or "") > (item.get("filled_at") or "") for other in items)
                    observed, filled_at = snapshot.get("observed_at"), item.get("filled_at")
                    if observed and filled_at and timestamp(observed) < timestamp(filled_at):
                        continue
                    if expected is None or abs(qty - expected) < 1e-7 or newer:
                        with self.store.connection(write=True) as db:
                            db.execute("""UPDATE fill_notifications SET position_qty=? WHERE scope=? AND brokerage_id=?
                                          AND position_qty IS NULL""", (qty, scope, item["brokerage_id"]))
                            publish(db, scope, self.broker.mode, filled_key(item["brokerage_id"]), "order_filled",
                                    order_payload(item, qty))
                        item["position_qty"] = qty
        return [item for row, item in zip(rows, items) if row["read_at"] is None]

    def acknowledge_fill(self, scope, broker_order_id):
        with self.store.connection(write=True) as db:
            updated = db.execute("""UPDATE fill_notifications SET read_at=COALESCE(read_at, ?)
                                    WHERE scope=? AND brokerage_id=?""", (iso(now()), scope, broker_order_id))
            if not updated.rowcount:
                raise HTTPException(404, "Fill notification not found.")
            mark_read(db, scope, filled_key(broker_order_id))

    def approve(self, scope, draft_id, assessment):
        with self.store.connection() as db:
            existing = db.execute("SELECT client_order_id FROM approvals WHERE draft_id=? AND scope=?", (draft_id, scope)).fetchone()
            stored = db.execute("SELECT * FROM drafts WHERE id=? AND scope=?", (draft_id, scope)).fetchone()
        if existing:
            return self.reconcile(scope, self.stored_order(scope, existing[0]))
        if not stored:
            raise HTTPException(404, "Draft not found.")
        if stored["expires_at"] <= iso(now()):
            raise HTTPException(409, "Draft expired. Generate a new preview.")
        draft = unpack(stored["details"])
        version = self.version(scope)
        snapshot = self.snapshot(scope)
        if snapshot.get("blocked") or snapshot["account"] != draft["account"] or draft["mode"] != self.broker.mode:
            raise HTTPException(409, "Brokerage account or mode is unavailable for this draft.")
        if snapshot["active"]:
            dupe = self.stored_order(scope, "tv-" + draft_id)
            if dupe:
                return self.reconcile(scope, dupe)
            raise HTTPException(409, "Open orders must resolve before approval.")
        if any(p["quantity"] < 0 for p in snapshot["positions"]):
            raise HTTPException(409, "Rebalancing requires a long-only account.")
        if not is_open(self.market.execution_clock()):
            raise HTTPException(409, "Orders can only be submitted during a regular U.S. session.")
        if (assessment.get("withdrawal") or {}).get("status") == "waiting_fx":
            raise HTTPException(409, "A fresh USD/HKD rate is required before approving this order.")
        if "trigger" not in draft:
            raise HTTPException(409, "Generate a preview with the current rebalancing rules.")
        try:
            fresh = self.broker.quote(draft["symbol"], draft["side"])
        except BrokerError:
            fresh = None
        if not fresh:
            raise HTTPException(409, "A fresh execution quote is required.")
        if (fresh["price"] > draft["limit_price"] if draft["side"] == "buy" else fresh["price"] < draft["limit_price"]):
            raise HTTPException(409, "The quote moved outside this limit. Generate a new preview.")
        client_id = "tv-" + draft_id
        with self.store.connection(write=True) as db:
            existing = db.execute("SELECT broker_record FROM orders WHERE client_order_id=? AND scope=?", (client_id, scope)).fetchone()
            if existing:
                return unpack(existing[0])
            latest_draft = db.execute("SELECT id FROM drafts WHERE scope=? ORDER BY rowid DESC LIMIT 1", (scope,)).fetchone()
            latest_allocation = db.execute("SELECT id, report FROM allocations WHERE scope=? ORDER BY id DESC LIMIT 1", (scope,)).fetchone()
            if (stored["expires_at"] <= iso(now()) or latest_draft[0] != draft_id
                    or latest_allocation["id"] != stored["allocation_id"]):
                raise HTTPException(409, "This draft expired or was superseded. Generate a new preview.")
            if (self.ledger_version(db, scope) != version
                    or db.execute(f"SELECT 1 FROM orders WHERE scope=? AND status IN {ACTIVE_SQL}", (scope,)).fetchone()):
                raise HTTPException(409, "The order ledger changed. Refresh the rebalancing review.")
            if db.execute("SELECT 1 FROM shock_episodes WHERE scope=? AND symbol=?", (scope, draft["symbol"])).fetchone():
                raise HTTPException(409, "Market Shock Mode paused this preview. Review the current plan.")
            if db.execute("SELECT 1 FROM draft_invalidations WHERE draft_id=?", (draft_id,)).fetchone():
                raise HTTPException(409, "This draft was superseded. Generate a new preview.")
            report = unpack(latest_allocation["report"])
            policy = trade_policy(assessment, report)
            cov = np.asarray(report["cov"]) if report["cov"] is not None else None
            settings = drift_settings()
            actual = values(snapshot)
            hard = bool(breaches(actual, policy, cov))
            symbol, side = draft["symbol"], draft["side"]
            if (hard != (draft["trigger"] == "hard_limit") or draft["settings"] != list(settings)
                    or draft["withdrawal_usd"] != (assessment.get("withdrawal") or {}).get("usd_required")
                    or (not hard and not any(item[:2] == (symbol, side) for item in
                                             candidates(actual, report["weights"], settings, {*assessment["eligible"], *report["weights"]})))):
                raise HTTPException(409, "The rebalancing trigger changed. Generate a new preview.")
            quantity, _ = size(snapshot, symbol, side, draft["limit_price"], report["weights"].get(symbol, 0.),
                               settings, policy, cov, hard)
            if quantity != draft["quantity"]:
                raise HTTPException(409, "The whole-share adjustment changed. Generate a new preview.")
            if not is_open(self.market.execution_clock()):
                raise HTTPException(409, "The regular U.S. session closed before approval.")
            approved_at = iso(now())
            before = next((p["quantity"] for p in snapshot["positions"] if p["symbol"] == symbol), 0.)
            record = {**draft, "approved_at": approved_at, "client_order_id": client_id, "status": "pending_submission",
                      "position_before": before}
            db.execute("INSERT INTO approvals VALUES (?, ?, ?, ?)", (draft_id, scope, approved_at, client_id))
            db.execute("INSERT INTO orders VALUES (?, ?, NULL, ?, ?)", (client_id, scope, "pending_submission", pack(record)))
        # The transaction above claims the one submission attempt. Even if the
        # process dies after sending it, subsequent requests only reconcile.
        try:
            if not is_open(self.market.execution_clock()):
                raise Rejected("The regular U.S. session closed before submission.")
            updates = self.broker.submit(draft, client_id)
        except BrokerError as exc:
            try:
                found = self.broker.lookup(draft, record)
            except BrokerError:
                found = None
            updates = found or ({"status": "rejected", "message": str(exc)} if isinstance(exc, Rejected)
                                else {"status": "pending_reconciliation", "message": "Awaiting brokerage confirmation of the original client order ID."})
        return self.set_status(scope, record, updates)
