import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    scope TEXT PRIMARY KEY, answers TEXT NOT NULL, assessment TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS questionnaire_progress (
    scope TEXT PRIMARY KEY, answers TEXT NOT NULL, step INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_goals (
    scope TEXT PRIMARY KEY, amount REAL NOT NULL, currency TEXT NOT NULL, target_date TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_snapshots (
    scope TEXT NOT NULL, session_date TEXT NOT NULL, record TEXT NOT NULL,
    PRIMARY KEY(scope, session_date)
);
CREATE TABLE IF NOT EXISTS asset_directory (
    scope TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, observed_at TEXT NOT NULL,
    PRIMARY KEY(scope, symbol)
);
CREATE TABLE IF NOT EXISTS allocations (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, generated_at TEXT NOT NULL, report TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS allocations_scope ON allocations(scope, id);
CREATE TABLE IF NOT EXISTS asset_selections (
    scope TEXT NOT NULL, list TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
    PRIMARY KEY(scope, list, symbol)
);
CREATE TABLE IF NOT EXISTS allocation_analyses (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, allocation_id INTEGER NOT NULL REFERENCES allocations(id),
    selections TEXT NOT NULL, details TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signals (
    symbol TEXT NOT NULL, dataset TEXT NOT NULL, generated_at TEXT NOT NULL, record TEXT NOT NULL,
    PRIMARY KEY(dataset, symbol, generated_at)
);
CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, allocation_id INTEGER NOT NULL REFERENCES allocations(id),
    expires_at TEXT NOT NULL, details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS drafts_scope ON drafts(scope);
CREATE TABLE IF NOT EXISTS draft_invalidations (
    draft_id TEXT PRIMARY KEY REFERENCES drafts(id), invalidated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    draft_id TEXT PRIMARY KEY REFERENCES drafts(id), scope TEXT NOT NULL, approved_at TEXT NOT NULL,
    client_order_id TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    client_order_id TEXT PRIMARY KEY REFERENCES approvals(client_order_id),
    scope TEXT NOT NULL, brokerage_id TEXT, status TEXT NOT NULL, broker_record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS orders_scope ON orders(scope);
CREATE TABLE IF NOT EXISTS notification_events (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, event_key TEXT NOT NULL, event_type TEXT NOT NULL,
    mode TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, read_at TEXT,
    UNIQUE(scope, event_key)
);
CREATE INDEX IF NOT EXISTS notification_events_scope ON notification_events(scope, id);
CREATE TABLE IF NOT EXISTS risk_episodes (scope TEXT PRIMARY KEY, event_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shock_episodes (
    scope TEXT NOT NULL, symbol TEXT NOT NULL, episode TEXT NOT NULL, ny_date TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(scope,symbol)
);
CREATE TABLE IF NOT EXISTS fill_notifications (
    scope TEXT NOT NULL, brokerage_id TEXT NOT NULL, client_order_id TEXT NOT NULL REFERENCES orders(client_order_id),
    created_at TEXT NOT NULL, read_at TEXT, position_qty REAL,
    PRIMARY KEY(scope, brokerage_id)
);
CREATE TABLE IF NOT EXISTS auto_trade_control (
    scope TEXT PRIMARY KEY, enabled INTEGER NOT NULL, dry_run INTEGER NOT NULL, halted INTEGER NOT NULL,
    halt_reason TEXT, failures INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auto_trade_events (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, ny_date TEXT, created_at TEXT NOT NULL, outcome TEXT NOT NULL,
    reason TEXT, symbol TEXT, side TEXT, quantity REAL, notional REAL, draft_id TEXT, client_order_id TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS auto_trade_events_scope ON auto_trade_events(scope, id);
"""


class Store:
    def __init__(self, path):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()


def pack(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":"))


def unpack(value):
    return json.loads(value)
