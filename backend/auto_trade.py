"""Opt-in automated order submission.

Auto trade is a second, independent switch on top of the manual approval flow.
The server must opt in with TAVRENIQ_AUTO_TRADE=true, the account owner must
arm it from Settings, and every automated submission still passes through
Trading.approve() so the draft, quote, session, ledger and risk checks apply.

Defaults are deliberately conservative: hard-limit reviews only, a small
per-order and daily notional budget, a daily order count, and dry run on.
"""
import logging
import os
from datetime import timedelta
from threading import Lock

from fastapi import HTTPException

from .market import ET, is_open, iso, now
from .store import pack, unpack

LOG = logging.getLogger(__name__)

KNOWN_TRIGGERS = ("hard_limit", "routine_drift", "cash_available", "zero_target_exit")
AUDITED_BLOCKS = {
    "signal_not_ready", "trigger_not_allowed", "symbol_not_allowed", "max_notional",
    "daily_notional", "daily_orders", "draft_rejected", "plan_unavailable", "broker_error", "error",
}
SKIPPED = {"deployment_disabled", "live_disabled", "not_enabled", "halted", "market_closed", "no_draft",
           "no_profile", "busy"}
STATE_FIELDS = ("enabled", "dry_run", "halted", "halt_reason", "failures", "updated_at")


def flag(name, default=False):
    value = os.getenv(name)
    return default if value is None else value.strip().lower() == "true"


def fraction(name, default):
    try:
        return max(0., float(os.getenv(name, str(default))))
    except ValueError:
        return default


def whole(name, default):
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def auto_limits():
    symbols = [item.strip().upper() for item in os.getenv("TAVRENIQ_AUTO_TRADE_SYMBOLS", "").split(",") if item.strip()]
    triggers = [item.strip().lower() for item in os.getenv(
        "TAVRENIQ_AUTO_TRADE_TRIGGERS", "hard_limit,cash_available,routine_drift,zero_target_exit").split(",")
        if item.strip()]
    return {
        "max_notional": fraction("TAVRENIQ_AUTO_TRADE_MAX_NOTIONAL", 25000.),
        "daily_notional": fraction("TAVRENIQ_AUTO_TRADE_DAILY_NOTIONAL", 50000.),
        "max_orders_per_day": whole("TAVRENIQ_AUTO_TRADE_MAX_ORDERS_PER_DAY", 3),
        "symbols": symbols or None,
        "triggers": [item for item in triggers if item in KNOWN_TRIGGERS] or ["hard_limit"],
        "allow_waiting_signal": flag("TAVRENIQ_AUTO_TRADE_ALLOW_WAITING_SIGNAL", False),
        "poll_seconds": whole("TAVRENIQ_AUTO_TRADE_POLL_SECONDS", 60),
    }


class AutoTrader:
    def __init__(self, store, mode):
        self.store, self.mode = store, mode
        self._locks = {}
        self._locks_guard = Lock()

    # -- policy ---------------------------------------------------------
    def deployment_enabled(self):
        return flag("TAVRENIQ_AUTO_TRADE", False)

    def live_allowed(self):
        return flag("TAVRENIQ_AUTO_TRADE_LIVE", False)

    def available(self):
        return self.deployment_enabled() and (self.mode != "live" or self.live_allowed())

    def limits(self):
        return auto_limits()

    def default_dry_run(self):
        return flag("TAVRENIQ_AUTO_TRADE_DRY_RUN", True)

    # -- control state --------------------------------------------------
    def control(self, scope):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM auto_trade_control WHERE scope=?", (scope,)).fetchone()
        if row:
            return dict(row)
        with self.store.connection(write=True) as db:
            db.execute("""INSERT OR IGNORE INTO auto_trade_control
                          (scope, enabled, dry_run, halted, halt_reason, failures, updated_at)
                          VALUES (?, 0, ?, 0, NULL, 0, ?)""",
                       (scope, 1 if self.default_dry_run() else 0, iso(now())))
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM auto_trade_control WHERE scope=?", (scope,)).fetchone()
        return dict(row) if row else {"scope": scope, "enabled": 0, "dry_run": 1, "halted": 0,
                                      "halt_reason": None, "failures": 0, "updated_at": iso(now())}

    def _update(self, scope, **fields):
        self.control(scope)
        fields["updated_at"] = iso(now())
        assignments = ", ".join(f"{key}=?" for key in fields)
        with self.store.connection(write=True) as db:
            db.execute(f"UPDATE auto_trade_control SET {assignments} WHERE scope=?", (*fields.values(), scope))

    def configure(self, scope, body):
        if not isinstance(body, dict) or not set(body) <= {"enabled", "dry_run"} or not body:
            raise HTTPException(422, "Choose enabled or dry_run.")
        for key in body:
            if type(body[key]) is not bool:
                raise HTTPException(422, f"{key} must be true or false.")
        control = self.control(scope)
        if body.get("enabled"):
            if not self.deployment_enabled():
                raise HTTPException(409, "Auto trade is disabled by the server configuration.")
            if self.mode == "live" and not self.live_allowed():
                raise HTTPException(409, "Live automated trading is disabled by the server configuration.")
            if control["halted"]:
                raise HTTPException(409, "Resume automated trading after the halt before enabling it.")
        if "dry_run" in body and control["dry_run"] != int(body["dry_run"]):
            self._update(scope, dry_run=int(body["dry_run"]))
            self.record(scope, "dry_run_off" if not body["dry_run"] else "dry_run_on")
        if "enabled" in body and control["enabled"] != int(body["enabled"]):
            self._update(scope, enabled=int(body["enabled"]))
            self.record(scope, "enabled" if body["enabled"] else "disabled")

    def halt(self, scope, reason=None):
        reason = reason if isinstance(reason, str) and reason.strip() else "Stopped by the account owner."
        self._update(scope, enabled=0, halted=1, halt_reason=reason[:240])
        self.record(scope, "halted", detail=reason[:240])

    def resume(self, scope):
        self._update(scope, halted=0, halt_reason=None, failures=0)
        self.record(scope, "resumed")

    # -- audit ----------------------------------------------------------
    def record(self, scope, outcome, reason=None, *, symbol=None, side=None, quantity=None, notional=None,
               draft_id=None, client_order_id=None, detail=None, market=None):
        if outcome == "blocked" and reason in SKIPPED:
            return
        if outcome == "blocked" and reason not in AUDITED_BLOCKS:
            return
        stamp = iso(now())
        ny_date = market.execution_clock().astimezone(ET).date().isoformat() if market is not None else None
        with self.store.connection(write=True) as db:
            if outcome in {"blocked", "dry_run"}:
                last = db.execute("""SELECT outcome, reason, draft_id, created_at FROM auto_trade_events
                                     WHERE scope=? ORDER BY id DESC LIMIT 1""", (scope,)).fetchone()
                if (last and last["outcome"] == outcome and last["reason"] == reason
                        and last["draft_id"] == draft_id
                        and last["created_at"] > iso(now() - timedelta(minutes=15))):
                    return
            db.execute("""INSERT INTO auto_trade_events
                          (scope, ny_date, created_at, outcome, reason, symbol, side, quantity, notional,
                           draft_id, client_order_id, detail)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (scope, ny_date, stamp, outcome, reason, symbol, side, quantity, notional,
                        draft_id, client_order_id, detail[:400] if isinstance(detail, str) else None))

    def usage(self, scope, ny_date):
        with self.store.connection() as db:
            rows = db.execute("""SELECT outcome, COUNT(*) AS count, COALESCE(SUM(notional), 0) AS notional
                                 FROM auto_trade_events WHERE scope=? AND ny_date=? AND outcome IN ('submitted', 'dry_run')
                                 GROUP BY outcome""", (scope, ny_date)).fetchall()
        totals = {row["outcome"]: {"count": row["count"], "notional": row["notional"]} for row in rows}
        submitted = totals.get("submitted", {"count": 0, "notional": 0.})
        dry = totals.get("dry_run", {"count": 0, "notional": 0.})
        return {"date": ny_date, "submitted": submitted["count"], "submitted_notional": round(submitted["notional"], 2),
                "dry_runs": dry["count"], "dry_run_notional": round(dry["notional"], 2)}

    def events(self, scope, limit=20):
        with self.store.connection() as db:
            rows = db.execute("""SELECT * FROM auto_trade_events WHERE scope=?
                                 ORDER BY id DESC LIMIT ?""", (scope, limit)).fetchall()
        return [dict(row) for row in rows]

    def state(self, scope, market):
        control = self.control(scope)
        ny_date = market.execution_clock().astimezone(ET).date().isoformat()
        return {
            "deployment_enabled": self.deployment_enabled(), "available": self.available(),
            "live_allowed": self.live_allowed(), "mode": self.mode,
            "enabled": bool(control["enabled"]), "dry_run": bool(control["dry_run"]),
            "halted": bool(control["halted"]), "halt_reason": control["halt_reason"],
            "failures": control["failures"], "updated_at": control["updated_at"],
            "limits": self.limits(), "usage": self.usage(scope, ny_date), "events": self.events(scope),
        }

    # -- evaluation -----------------------------------------------------
    def _lock(self, scope):
        with self._locks_guard:
            return self._locks.setdefault(scope, Lock())

    def tag_order(self, scope, order):
        """Mark the order record as auto-submitted after the broker claim succeeds."""
        client_id = order["client_order_id"]
        stamp = iso(now())
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT broker_record FROM orders WHERE scope=? AND client_order_id=?",
                             (scope, client_id)).fetchone()
            if not row:
                return order
            record = unpack(row["broker_record"])
            record["auto"] = True
            record["auto_at"] = stamp
            db.execute("UPDATE orders SET broker_record=? WHERE scope=? AND client_order_id=?",
                       (pack(record), scope, client_id))
        return {**order, "auto": True, "auto_at": stamp}

    def _note_failure(self, scope, control):
        failures = (control["failures"] or 0) + 1
        if failures >= 3:
            self._update(scope, enabled=0, halted=1, failures=failures,
                         halt_reason="Halted after three consecutive auto-trade errors.")
            self.record(scope, "halted", reason="error", detail="Three consecutive evaluation errors.")
        else:
            self._update(scope, failures=failures)

    def run(self, scope, market, trading, profile, plan, signals):
        lock = self._lock(scope)
        if not lock.acquire(blocking=False):
            return {"outcome": "skipped", "reason": "busy"}
        try:
            return self._run(scope, market, trading, profile, plan, signals)
        finally:
            lock.release()

    def _run(self, scope, market, trading, profile, plan, signals):
        control = self.control(scope)
        if not self.deployment_enabled():
            return {"outcome": "skipped", "reason": "deployment_disabled"}
        if self.mode == "live" and not self.live_allowed():
            return {"outcome": "skipped", "reason": "live_disabled"}
        if control["halted"]:
            return {"outcome": "skipped", "reason": "halted"}
        if not control["enabled"]:
            return {"outcome": "skipped", "reason": "not_enabled"}
        clock = market.execution_clock()
        if not is_open(clock):
            return {"outcome": "skipped", "reason": "market_closed"}
        saved = profile(scope)
        if not saved:
            return {"outcome": "skipped", "reason": "no_profile"}
        limits = self.limits()
        try:
            review = plan(scope, saved, signals())
        except HTTPException as exc:
            self.record(scope, "blocked", "plan_unavailable", detail=str(exc.detail), market=market)
            return {"outcome": "blocked", "reason": "plan_unavailable", "detail": exc.detail}
        except Exception as exc:  # pragma: no cover - defensive
            LOG.exception("Auto-trade plan failed")
            self._note_failure(scope, control)
            self.record(scope, "error", "error", detail=str(exc), market=market)
            return {"outcome": "error", "reason": "error"}
        draft = review.get("draft")
        if not draft:
            return {"outcome": "skipped", "reason": "no_draft", "status": review.get("status")}
        symbol, side = draft["symbol"], draft["side"]
        quantity, price = draft["quantity"], draft["limit_price"]
        notional = round(quantity * price, 2)
        tagged = {"draft_id": draft["id"], "symbol": symbol, "side": side, "quantity": quantity,
                  "notional": notional, "trigger": draft.get("trigger")}

        def blocked(reason, detail=None):
            self.record(scope, "blocked", reason, symbol=symbol, side=side, quantity=quantity,
                        notional=notional, draft_id=draft["id"], detail=detail, market=market)
            return {"outcome": "blocked", "reason": reason, "detail": detail, "draft": tagged}

        if (draft.get("review_status") == "waiting_signal"
                and not flag("TAVRENIQ_AUTO_TRADE_ALLOW_WAITING_SIGNAL", False)):
            return blocked("signal_not_ready")
        if draft.get("trigger") not in limits["triggers"]:
            return blocked("trigger_not_allowed", draft.get("trigger"))
        if limits["symbols"] and symbol not in limits["symbols"]:
            return blocked("symbol_not_allowed", symbol)
        if notional > limits["max_notional"]:
            return blocked("max_notional", f"{notional:.2f} > {limits['max_notional']:.2f}")
        usage = self.usage(scope, clock.astimezone(ET).date().isoformat())
        if usage["submitted"] >= limits["max_orders_per_day"]:
            return blocked("daily_orders", f"{usage['submitted']} >= {limits['max_orders_per_day']}")
        if usage["submitted_notional"] + notional > limits["daily_notional"]:
            return blocked("daily_notional", f"{usage['submitted_notional'] + notional:.2f} > {limits['daily_notional']:.2f}")
        if control["dry_run"]:
            self.record(scope, "dry_run", symbol=symbol, side=side, quantity=quantity, notional=notional,
                        draft_id=draft["id"], detail=draft.get("trigger"), market=market)
            return {"outcome": "dry_run", "draft": tagged}
        # The owner can halt or disarm while this evaluation is planning. Re-read
        # the control row immediately before submission so the kill switch wins.
        latest = self.control(scope)
        if latest["halted"] or not latest["enabled"]:
            return {"outcome": "skipped", "reason": "halted" if latest["halted"] else "not_enabled"}
        if latest["dry_run"]:
            self.record(scope, "dry_run", symbol=symbol, side=side, quantity=quantity, notional=notional,
                        draft_id=draft["id"], detail=draft.get("trigger"), market=market)
            return {"outcome": "dry_run", "draft": tagged}
        try:
            order = trading.approve(scope, draft["id"], saved["assessment"])
        except HTTPException as exc:
            return blocked("draft_rejected", str(exc.detail))
        except Exception as exc:  # pragma: no cover - defensive
            LOG.exception("Auto-trade submission failed")
            self._note_failure(scope, control)
            self.record(scope, "error", "broker_error", detail=str(exc), market=market)
            return {"outcome": "error", "reason": "broker_error"}
        order = self.tag_order(scope, order)
        self._update(scope, failures=0)
        self.record(scope, "submitted", symbol=symbol, side=side, quantity=quantity, notional=notional,
                    draft_id=draft["id"], client_order_id=order["client_order_id"],
                    detail=order.get("status"), market=market)
        return {"outcome": "submitted", "order": order, "draft": tagged}
