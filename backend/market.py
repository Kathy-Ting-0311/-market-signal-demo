import logging
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import numpy as np
import pandas as pd
import yfinance as yf

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
REPLAY_DAY = date(2025, 11, 28)
CALENDAR = xcals.get_calendar("XNYS")
PAIRS = {("1d", "1m"), ("1mo", "1d")}
PRICES = {"SPY": 682, "VXUS": 73, "BND": 74, "AAPL": 276, "MSFT": 492, "NVDA": 178}
LOG = logging.getLogger(__name__)


def now():
    return datetime.now(UTC)


def iso(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def session(day, direction="previous"):
    return CALENDAR.date_to_session(pd.Timestamp(day), direction=direction)


def completed(clock):
    current = session(clock.astimezone(ET).date())
    return current if CALENDAR.session_close(current) <= clock else CALENDAR.previous_session(current)


def is_open(clock):
    current = session(clock.astimezone(ET).date())
    return CALENDAR.session_open(current) <= clock < CALENDAR.session_close(current)


def session_status(clock):
    label = session(clock.astimezone(ET).date(), direction="next")
    if CALENDAR.session_open(label) <= clock:
        label = CALENDAR.next_session(label)
    opened = is_open(clock)
    current = session(clock.astimezone(ET).date()) if opened else completed(clock)
    return {"open": opened, "ny_date": current.date().isoformat(),
            "opens_at": iso(CALENDAR.session_open(current)), "closes_at": iso(CALENDAR.session_close(current)),
            "next_open": iso(CALENDAR.session_open(label))}


def forecast_window(label):
    first = CALENDAR.next_session(label)
    last = CALENDAR.session_offset(label, 3)
    return {
        "start": iso(CALENDAR.session_open(first)),
        "ny_start": first.date().isoformat(), "ny_end": last.date().isoformat(),
        "end": iso(CALENDAR.session_close(last)),
        "expires_at": iso(CALENDAR.session_close(last)),
    }


@lru_cache(maxsize=12)
def synthetic(symbol, interval):
    seed = list(PRICES).index(symbol)
    rng = np.random.default_rng(seed + 44)
    replay = session(REPLAY_DAY)
    labels = CALENDAR.sessions_in_range("2022-01-03", replay)
    market = np.random.default_rng(17).normal(.00033, .008, len(labels))
    moves = market * [.95, .80, -.06, 1.1, 1.2, 1.45][seed]
    moves += rng.normal(.0001, [.003, .0045, .0024, .009, .009, .014][seed], len(labels))
    # A fixed regime gives Replay a reproducible training set and actionable ETF signals.
    regime = np.sin(np.arange(len(labels)) / (8 + seed)) * (.005 if seed != 2 else .0012)
    moves += regime
    if symbol == "SPY":
        moves[-6:] = [.007, .004, .008, .003, .006, .009]
    closes = np.exp(np.cumsum(moves))
    closes *= PRICES[symbol] / closes[-1]
    if interval == "1m":
        begin, end = CALENDAR.session_open(replay), CALENDAR.session_close(replay)
        stamps = pd.date_range(begin, end, freq="min", inclusive="left")
        path = np.cumsum(rng.normal(0, .00036, len(stamps)))
        trend = np.linspace(np.log(closes[-2] / closes[-1]), -path[-1], len(stamps))
        closes = closes[-1] * np.exp(path + trend)
        scale = .00036
    else:
        stamps = pd.DatetimeIndex([CALENDAR.session_close(label) for label in labels])
        scale = .003
    opens = np.r_[closes[0], closes[:-1]] * (1 + rng.normal(0, scale / 2, len(closes)))
    return pd.DataFrame({
        "Open": opens, "High": np.maximum(opens, closes) * (1 + rng.uniform(0, scale, len(closes))),
        "Low": np.minimum(opens, closes) * (1 - rng.uniform(0, scale, len(closes))),
        "Close": closes, "Volume": rng.integers(20000, 450000, len(closes)) * (80 if interval == "1d" else 1),
    }, index=stamps)


class Market:
    def __init__(self, replay):
        self.replay = replay
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.cache = {}
        self.failures = {}
        self.inflight = {}
        self.lock = Lock()

    def clock(self):
        return CALENDAR.session_close(session(REPLAY_DAY)).to_pydatetime() if self.replay else now()

    def execution_clock(self):
        if self.replay:
            return self.clock() - timedelta(seconds=30)
        return self.clock()

    def fetch(self, symbol, interval, period):
        for attempt in range(2):
            try:
                frame = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False,
                                                  prepost=False, raise_errors=True, timeout=5)
                if frame.empty:
                    raise ValueError("Empty history")
                if symbol == "HKD=X":
                    close = pd.to_numeric(frame.Close, errors="coerce")
                    # Observe daily bars only once the vendor's local day has ended.
                    ready = close.index + (pd.DateOffset(days=1) if interval == "1d" else pd.Timedelta(minutes=5))
                    close.index = ready.tz_convert("UTC")
                    close = close[(close > 0) & np.isfinite(close) & (close.index <= now())]
                    if close.empty:
                        raise ValueError("No completed FX bars")
                    return close[~close.index.duplicated(keep="last")].sort_index(), now()
                fields = ["Open", "High", "Low", "Close", "Volume"]
                if interval == "1d":
                    frame = frame[fields + ["Adj Close"]].apply(pd.to_numeric, errors="coerce")
                    frame["RawClose"] = frame["Close"]
                    frame[fields[:4]] = frame[fields[:4]].mul(frame["Adj Close"] / frame["Close"], axis=0)
                else:
                    frame = frame[fields].apply(pd.to_numeric, errors="coerce")
                frame = frame.replace([np.inf, -np.inf], np.nan).dropna()
                frame = frame[(frame[["Open", "High", "Low", "Close"]] > 0).all(axis=1) & (frame.Volume >= 0)]
                if interval == "1d":
                    frame = frame.loc[[CALENDAR.is_session(stamp.date()) for stamp in frame.index]].copy()
                    frame.index = pd.DatetimeIndex([CALENDAR.session_close(session(stamp.date())) for stamp in frame.index])
                    frame = frame[frame.index <= CALENDAR.session_close(completed(now()))]
                else:
                    frame.index = frame.index.tz_convert("UTC")
                    observed = now()
                    frame = frame.loc[[is_open(stamp) and stamp <= observed for stamp in frame.index]]
                frame = frame[~frame.index.duplicated(keep="last")].sort_index()
                if frame.empty:
                    raise ValueError("No completed valid bars")
                return frame, now()
            except Exception as exc:
                LOG.warning("Yahoo %s %s attempt %d: %s", symbol, interval, attempt + 1, type(exc).__name__)
                if attempt == 0:
                    sleep(.45)
        raise ValueError("Yahoo Finance temporarily unavailable")

    def store_result(self, key, future):
        with self.lock:
            self.inflight.pop(key, None)
            try:
                self.cache[key] = future.result()
                self.failures.pop(key, None)
            except Exception:
                self.failures[key] = monotonic()

    def read(self, symbol, interval):
        if self.replay:
            if symbol == "HKD=X":
                start = pd.Timestamp("2022-01-01", tz="UTC") if interval == "1d" else pd.Timestamp(self.clock() - timedelta(days=1))
                stamps = pd.date_range(start, iso(self.clock()), freq="D" if interval == "1d" else "5min", tz="UTC")
                rates = 7.80 + .018 * np.sin(stamps.asi8 / pd.Timedelta(days=39).value)
                return pd.Series(rates, index=stamps), now(), True
            if symbol not in PRICES:
                return pd.DataFrame(), None, False
            return synthetic(symbol, interval), now(), True
        key = (symbol, interval)
        clock = now()
        fx = symbol == "HKD=X"
        latest_close = CALENDAR.session_close(completed(clock))
        ttl = (300 if interval == "5m" else 3600) if fx else ((50 if is_open(clock) else 900) if interval == "1m" else 3600)
        with self.lock:
            cached = self.cache.get(key)
            if cached:
                if not fx and ((interval == "1d" and cached[0].index[-1] < latest_close)
                               or (interval == "1m" and is_open(clock) and (clock - cached[0].index[-1]).total_seconds() > 180)):
                    ttl = min(ttl, 60)
                new_session = not fx and cached[1] < latest_close
                if interval == "1m" and is_open(clock):
                    new_session = new_session or cached[1] < CALENDAR.session_open(session(clock.astimezone(ET).date()))
                if not new_session and (clock - cached[1]).total_seconds() < ttl:
                    return (*cached, True)
            if monotonic() - self.failures.get(key, float("-inf")) < 45:
                return (*cached, False) if cached else (pd.DataFrame(), None, False)
            future = self.inflight.get(key)
            created = future is None
            if created:
                future = self.pool.submit(self.fetch, symbol, interval, "5d" if interval in {"1m", "5m"} else "5y")
                self.inflight[key] = future
        if created:
            future.add_done_callback(lambda finished: self.store_result(key, finished))
        try:
            return (*future.result(timeout=12), True)
        except (TimeoutError, ValueError):
            return (*cached, False) if cached else (pd.DataFrame(), None, False)

    def bars(self, symbol, period, interval):
        frame, fetched, healthy = self.read(symbol, interval)
        if not frame.empty:
            if period == "1mo":
                frame = frame[frame.index >= frame.index[-1] - pd.DateOffset(months=1)]
                healthy = healthy and frame.index[-1] == CALENDAR.session_close(completed(self.clock()))
            else:
                day = frame.index[-1].tz_convert(ET).date()
                frame = frame[frame.index.tz_convert(ET).date == day]
                expected = (session(self.clock().astimezone(ET).date()) if is_open(self.clock())
                            else completed(self.clock()))
                healthy = healthy and day == expected.date()
        calendar = session_status(self.clock())
        opened = calendar["open"]
        if opened and interval == "1m" and not frame.empty:
            healthy = healthy and (self.clock() - frame.index[-1]).total_seconds() <= 180
        if self.replay:
            status = "replay"
        elif not healthy:
            status = "cached" if not frame.empty else "unavailable"
        elif not opened:
            status = "closed"
        else:
            status = "intraday" if interval == "1m" else "completed_daily"
        return {
            "symbol": symbol, "source": "Synthetic fixture" if self.replay else "Yahoo Finance",
            "replay": self.replay, "simulated": self.replay, "status": status, "session_open": opened,
            "session": calendar, "ny_date": (frame.index[-1].tz_convert(ET).date().isoformat()
                                            if not frame.empty else None),
            "adjustment": ("synthetic" if self.replay else
                           "Yahoo split- and dividend-adjusted OHLC" if interval == "1d" else "Yahoo raw intraday OHLC"),
            "market_at": iso(frame.index[-1]) if not frame.empty else None,
            "fetched_at": iso(fetched) if fetched else None,
            "bars": [{"time": int(ts.timestamp()), "open": round(row.Open, 4), "high": round(row.High, 4),
                      "low": round(row.Low, 4), "close": round(row.Close, 4), "volume": int(row.Volume),
                      **({"raw_close": round(row.RawClose, 4)} if "RawClose" in frame else {})}
                     for ts, row in frame.iterrows()],
        }

    def fx_history(self):
        return self.read("HKD=X", "1d")[0]

    def fx(self):
        rates, fetched, healthy = self.read("HKD=X", "5m")
        age_limit = int(os.getenv("TAVRENIQ_FX_MAX_AGE_SECONDS", "21600"))
        if rates.empty:
            return {"rate": None, "market_at": None, "fetched_at": None, "status": "unavailable",
                    "provider": "Yahoo Finance", "convention": "HKD per USD",
                    "previous": None, "change": None, "change_pct": None}
        stamp = rates.index[-1]
        age = (self.clock() - stamp).total_seconds()
        daily = self.read("HKD=X", "1d")[0]
        previous = float(daily.iloc[-1]) if not daily.empty and daily.index[-1] < stamp else None
        change = (float(rates.iloc[-1]) - previous) if previous is not None else None
        change_pct = (change / previous) if previous else None
        return {"rate": float(rates.iloc[-1]), "market_at": iso(stamp), "fetched_at": iso(fetched),
                "status": "fresh" if healthy and 0 <= age <= age_limit else "stale",
                "provider": "Replay fixture" if self.replay else "Yahoo Finance · HKD=X",
                "convention": "HKD per USD", "previous": previous, "change": change, "change_pct": change_pct}

    def reference(self, symbol):
        intra = self.bars(symbol, "1d", "1m")
        if not intra["bars"] or intra["status"] in {"cached", "unavailable"}:
            return None
        bar = intra["bars"][-1]
        if intra["session_open"] and (self.clock().timestamp() - bar["time"]) > 180:
            return None
        return {"price": bar["close"], "timestamp": intra["market_at"], "source": intra["source"]}
