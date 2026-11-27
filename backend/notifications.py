import os
from uuid import uuid4

from .market import ET, is_open, iso, now
from .store import pack, unpack
from .stream import timestamp


def publish(db, scope, mode, key, kind, payload, read_at=None, created_at=None):
    stamp = iso(now())
    encoded = pack(payload)
    db.execute("""INSERT INTO notification_events(scope,event_key,event_type,mode,payload,created_at,updated_at,read_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(scope,event_key) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at
                  WHERE notification_events.payload <> excluded.payload""",
               (scope, key, kind, mode, encoded, created_at or stamp, stamp, read_at))


def order_payload(record, position=None):
    filled = record.get("filled_qty") or 0
    return {"client_order_id": record["client_order_id"], "brokerage_id": record.get("brokerage_id"),
            "symbol": record["symbol"], "side": record["side"], "quantity": record["quantity"],
            "filled": filled, "remaining_shares": max(0, record["quantity"] - filled),
            "average": record.get("filled_avg_price"), "position": position,
            "broker_message": record.get("message")}


def filled_key(brokerage_id):
    return f"fill:{brokerage_id}"


def mark_read(db, scope, key):
    stamp = iso(now())
    return db.execute("""UPDATE notification_events SET read_at=COALESCE(read_at, ?),
                         updated_at=CASE WHEN read_at IS NULL THEN ? ELSE updated_at END
                         WHERE scope=? AND event_key=?""", (stamp, stamp, scope, key)).rowcount


def invalidate(db, scope, mode, row, cause, draft=None):
    detail = unpack(row["details"])
    db.execute("INSERT OR IGNORE INTO draft_invalidations VALUES (?, ?)", (row["id"], iso(now())))
    publish(db, scope, mode, f"draft-invalid:{row['id']}", "draft_invalid", {
        "draft_id": row["id"], "symbol": detail["symbol"], "cause": cause,
        "replacement_id": draft["id"] if draft else None,
    })


def plan_events(db, scope, mode, review, draft):
    previous = db.execute("SELECT event_key FROM risk_episodes WHERE scope=?", (scope,)).fetchone()
    if review["current"]:
        key = previous[0] if previous else f"risk:{uuid4().hex}"
        if not previous:
            db.execute("INSERT INTO risk_episodes VALUES (?, ?)", (scope, key))
        publish(db, scope, mode, key, "risk_breach", {**review, "active": True,
                                                      "draft_id": draft["id"] if draft else None})
    elif previous:
        old = db.execute("SELECT payload FROM notification_events WHERE scope=? AND event_key=?", (scope, previous[0])).fetchone()
        if old:
            publish(db, scope, mode, previous[0], "risk_breach", {**unpack(old[0]), "active": False, "draft_id": None})
        db.execute("DELETE FROM risk_episodes WHERE scope=?", (scope,))
    if draft and draft["review_status"] in {"hard_breach", "ready"}:
        publish(db, scope, mode, f"draft:{draft['id']}", "draft_ready", {
            **{key: draft[key] for key in ("symbol", "side", "quantity", "trigger", "review_status")},
            "draft_id": draft["id"], **draft["constraints_review"],
        })


class Notifications:
    def __init__(self, store, mode):
        self.store, self.mode = store, mode

    def expire(self, scope):
        query = """SELECT d.id,d.details FROM drafts d WHERE d.scope=? AND d.expires_at<=?
                   AND NOT EXISTS (SELECT 1 FROM approvals WHERE draft_id=d.id)
                   AND NOT EXISTS (SELECT 1 FROM draft_invalidations WHERE draft_id=d.id)
                   ORDER BY d.rowid DESC LIMIT 1"""
        params = (scope, iso(now()))
        with self.store.connection() as db:
            due = db.execute(query, params).fetchone()
        if due:
            with self.store.connection(write=True) as db:
                due = db.execute(query, params).fetchone()
                if due:
                    invalidate(db, scope, self.mode, due, "expired")

    def listing(self, scope, before=None):
        self.expire(scope)
        self.import_fills(scope)
        with self.store.connection() as db:
            rows = db.execute("""SELECT id,event_type,mode,payload,created_at,updated_at,read_at FROM notification_events
                                 WHERE scope=? AND (? IS NULL OR id<?) ORDER BY id DESC LIMIT 101""", (scope, before, before)).fetchall()
            unread = db.execute("SELECT COUNT(*) FROM notification_events WHERE scope=? AND read_at IS NULL", (scope,)).fetchone()[0]
        return {"items": [{**dict(row), "payload": unpack(row["payload"])} for row in rows[:100]], "unread": unread,
                "before": rows[99]["id"] if len(rows) > 100 else None}

    def import_fills(self, scope):
        query = """SELECT n.*,o.broker_record FROM fill_notifications n JOIN orders o
                   ON o.scope=n.scope AND o.client_order_id=n.client_order_id WHERE n.scope=?
                   AND NOT EXISTS (SELECT 1 FROM notification_events e WHERE e.scope=n.scope
                                   AND e.event_key='fill:' || n.brokerage_id)"""
        with self.store.connection() as db:
            pending = db.execute(query, (scope,)).fetchall()
        if pending:
            with self.store.connection(write=True) as db:
                for row in db.execute(query, (scope,)).fetchall():
                    publish(db, scope, self.mode, filled_key(row["brokerage_id"]), "order_filled",
                            order_payload(unpack(row["broker_record"]), row["position_qty"]),
                            read_at=row["read_at"], created_at=row["created_at"])

    def revision(self, scope):
        self.expire(scope)
        with self.store.connection() as db:
            return tuple(db.execute("SELECT MAX(id),MAX(updated_at) FROM notification_events WHERE scope=?", (scope,)).fetchone())

    def get(self, scope, identifier):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM notification_events WHERE scope=? AND id=?", (scope, identifier)).fetchone()
        return {**dict(row), "payload": unpack(row["payload"])} if row else None

    def read(self, scope, identifier):
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT event_key,event_type,payload FROM notification_events WHERE scope=? AND id=?",
                             (scope, identifier)).fetchone()
            if not row:
                return False
            mark_read(db, scope, row["event_key"])
            if row["event_type"] == "order_filled":
                reference = unpack(row["payload"])["brokerage_id"]
                db.execute("UPDATE fill_notifications SET read_at=COALESCE(read_at, ?) WHERE scope=? AND brokerage_id=?",
                           (iso(now()), scope, reference))
            return True

    def draft_state(self, scope, original, latest):
        if not original or original == latest:
            return "current"
        with self.store.connection() as db:
            row = db.execute("""SELECT expires_at, EXISTS(SELECT 1 FROM approvals a WHERE a.draft_id=d.id) AS approved
                                FROM drafts d WHERE scope=? AND id=?""", (scope, original)).fetchone()
        if row and row["approved"]:
            return "submitted"
        return "expired" if row and row["expires_at"] <= iso(now()) else "replaced"

    def watch_symbols(self, scope):
        with self.store.connection() as db:
            return {row[0] for row in db.execute("SELECT symbol FROM shock_episodes WHERE scope=?", (scope,))}

    def finish_shock(self, db, scope, row, payload, cause):
        publish(db, scope, self.mode, f"shock-ended:{row['episode']}", "shock_ended", {**payload, "cause": cause})
        db.execute("DELETE FROM shock_episodes WHERE scope=? AND symbol=?", (scope, row["symbol"]))

    def shock_state(self, scope, alert):
        event_key = alert["event_key"]
        episode = event_key.split(":", 1)[1]
        with self.store.connection() as db:
            active = db.execute("SELECT payload FROM shock_episodes WHERE scope=? AND symbol=?",
                                (scope, alert["payload"]["symbol"])).fetchone()
            ended = db.execute("SELECT payload FROM notification_events WHERE scope=? AND event_key=?",
                               (scope, f"shock-ended:{episode}")).fetchone()
        if active:
            return "active", unpack(active[0])
        return "ended", unpack(ended[0]) if ended else alert["payload"]

    def session_shocks(self, scope, clock, watching=None):
        if not self.watch_symbols(scope):
            return
        with self.store.connection(write=True) as db:
            for row in db.execute("SELECT * FROM shock_episodes WHERE scope=?", (scope,)).fetchall():
                if watching is not None and row["symbol"] not in watching:
                    self.finish_shock(db, scope, row, unpack(row["payload"]), "untracked")
                elif not is_open(clock) or row["ny_date"] != clock.astimezone(ET).date().isoformat():
                    self.finish_shock(db, scope, row, unpack(row["payload"]), "session_closed")

    def observe_shock(self, scope, event, prior_close, feed, clock, holding):
        if feed not in {"iex", "sip", "fixture"} or not prior_close or not is_open(clock):
            return
        at = timestamp(event["at"])
        if not -5 <= (clock - at).total_seconds() <= 120 or at.astimezone(ET).date() != clock.astimezone(ET).date():
            return
        move = event["price"] / prior_close - 1.
        start = float(os.getenv("TAVRENIQ_SHOCK_START", ".05"))
        end = float(os.getenv("TAVRENIQ_SHOCK_END", ".03"))
        if not 0 < end < start < 1:
            raise ValueError("Market Shock end threshold must be positive and below the start threshold.")
        symbol = event["symbol"]
        payload = {"symbol": symbol, "move": round(move, 5), "source_at": event["at"], "feed": feed,
                   "holding": holding, "ny_date": event["ny_date"]}
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT * FROM shock_episodes WHERE scope=? AND symbol=?", (scope, symbol)).fetchone()
            if row and row["ny_date"] != event["ny_date"]:
                self.finish_shock(db, scope, row, unpack(row["payload"]), "session_closed")
                row = None
            if row:
                previous = unpack(row["payload"])
                if at <= timestamp(previous["source_at"]):
                    return
                if abs(move) <= end:
                    self.finish_shock(db, scope, row, payload, "within_band")
                elif abs(move - previous["move"]) >= .005 or holding != previous["holding"]:
                    db.execute("UPDATE shock_episodes SET payload=? WHERE scope=? AND symbol=?", (pack(payload), scope, symbol))
                    publish(db, scope, self.mode, f"shock:{row['episode']}", "shock_started", payload)
            elif abs(move) >= start:
                episode = uuid4().hex
                db.execute("INSERT INTO shock_episodes VALUES (?, ?, ?, ?, ?)", (scope, symbol, episode, event["ny_date"], pack(payload)))
                publish(db, scope, self.mode, f"shock:{episode}", "shock_started", payload)
                current = db.execute("""SELECT id,details FROM drafts WHERE scope=? AND id NOT IN
                                        (SELECT draft_id FROM approvals WHERE scope=?) AND id NOT IN
                                        (SELECT draft_id FROM draft_invalidations) ORDER BY rowid DESC LIMIT 1""",
                                     (scope, scope)).fetchone()
                if current and unpack(current["details"])["symbol"] == symbol:
                    invalidate(db, scope, self.mode, current, "market_shock")
