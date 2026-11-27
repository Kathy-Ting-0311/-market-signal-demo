import asyncio
import json
import math
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .assets import alpaca_symbol, canonical
from .market import CALENDAR, ET, is_open, iso, session, session_status

FEEDS = {"iex": "IEX", "sip": "SIP", "delayed_sip": "Delayed SIP"}


@lru_cache(maxsize=16)
def regular_bounds(day):
    if not CALENDAR.is_session(day):
        return None
    label = session(day)
    return CALENDAR.session_open(label).to_pydatetime(), CALENDAR.session_close(label).to_pydatetime()


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def provider_event(record):
    kind = record.get("T")
    if kind not in {"t", "b", "u"}:
        return None
    try:
        symbol = canonical(record["S"])
        if not symbol:
            return None
        stamp = timestamp(record["t"])
        day = stamp.astimezone(ET).date()
        bounds = regular_bounds(day)
        if not bounds or not bounds[0] <= stamp < bounds[1]:
            return None
        if kind == "t":
            price = float(record["p"])
            if not math.isfinite(price) or price <= 0:
                return None
            return {"type": "trade", "symbol": symbol, "ny_date": day.isoformat(), "at": iso(stamp), "price": price}
        bar = {field: float(record[key]) for field, key in
               (("open", "o"), ("high", "h"), ("low", "l"), ("close", "c"), ("volume", "v"))}
        if not all(math.isfinite(value) and value >= 0 for value in bar.values()) or bar["low"] <= 0:
            return None
        return {"type": "bar", "symbol": symbol, "ny_date": day.isoformat(), "at": iso(stamp),
                "correction": kind == "u", "bar": {"time": int(stamp.timestamp()), **bar}}
    except (TypeError, ValueError, KeyError, OverflowError):
        return None


class ProviderUnavailable(Exception):
    pass


class MarketStream:
    def __init__(self, feed, key, secret, connector=connect):
        self.feed, self.key, self.secret = feed, key, secret
        self.enabled = bool(key and secret)
        self.connect = connector
        self.subscribers = {}
        self.changed = asyncio.Event()
        self.task = None
        self.confirmed = set()
        self.phase = "reconnecting" if self.enabled else "unavailable"
        self.epoch = 0
        self.trade_batch = {}
        self.flush = None
        self.rest = httpx.Client(timeout=5, headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    def desired(self):
        return set().union(*self.subscribers.values()) if self.subscribers else set()

    def state(self):
        return {"type": "state", "feed": self.feed, "phase": self.phase,
                "symbols": sorted(self.confirmed), "epoch": self.epoch}

    @staticmethod
    def enqueue(queue, message):
        if queue.full():
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait({"type": "backfill"})
        queue.put_nowait(message)

    def broadcast(self, message):
        for queue, symbols in self.subscribers.items():
            if not message.get("symbol") or message["symbol"] in symbols:
                self.enqueue(queue, message)

    def register(self):
        queue = asyncio.Queue(maxsize=512)
        self.subscribers[queue] = set()
        self.enqueue(queue, self.state())
        return queue

    def subscribe(self, queue, symbols):
        self.subscribers[queue] = set(symbols)
        self.changed.set()
        self.enqueue(queue, self.state())
        if self.enabled and self.desired() and (not self.task or self.task.done()):
            self.task = asyncio.create_task(self.run())

    def unregister(self, queue):
        self.subscribers.pop(queue, None)
        self.changed.set()

    def announce(self, phase):
        self.phase = phase
        self.broadcast(self.state())

    def flush_quotes(self):
        self.flush = None
        for trade in self.trade_batch.values():
            self.broadcast(trade)
        self.trade_batch.clear()

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        if self.flush:
            self.flush.cancel()
        self.rest.close()

    async def run(self):
        backoff = 1
        while self.desired():
            self.announce("reconnecting")
            try:
                async with self.connect(f"wss://stream.data.alpaca.markets/v2/{self.feed}", open_timeout=8,
                                        ping_interval=15, ping_timeout=10) as socket:
                    # Alpaca sends a welcome before the authentication acknowledgment.
                    await socket.send(json.dumps({"action": "auth", "key": self.key, "secret": self.secret}))
                    while True:
                        batch = json.loads(await asyncio.wait_for(socket.recv(), timeout=8))
                        if any(item.get("T") == "error" for item in batch):
                            raise ProviderUnavailable
                        if any(item.get("T") == "success" and item.get("msg") == "authenticated" for item in batch):
                            break
                    self.epoch += 1
                    backoff = 1
                    await self.connected(socket)
            except ProviderUnavailable:
                self.announce("unavailable")
                backoff = max(15, backoff)
            except (WebSocketException, OSError, ValueError, asyncio.TimeoutError):
                self.announce("reconnecting")
            finally:
                self.confirmed.clear()
                self.trade_batch.clear()
                self.broadcast(self.state())
            if self.desired():
                await asyncio.sleep(backoff)
                backoff = min(30, backoff * 2)
        self.announce("reconnecting")

    async def connected(self, socket):
        subscribed = set()
        reading = asyncio.create_task(socket.recv())
        changed = asyncio.create_task(self.changed.wait())
        try:
            while True:
                desired = self.desired()
                for action, difference in (("unsubscribe", subscribed - desired), ("subscribe", desired - subscribed)):
                    if difference:
                        await socket.send(json.dumps({"action": action, **{key: sorted(alpaca_symbol(symbol) for symbol in difference)
                                                 for key in ("trades", "bars", "updatedBars")}}))
                subscribed = desired
                if not desired:
                    return
                done, _ = await asyncio.wait((reading, changed), return_when=asyncio.FIRST_COMPLETED)
                if changed in done:
                    self.changed.clear()
                    changed = asyncio.create_task(self.changed.wait())
                if reading in done:
                    data = json.loads(reading.result())
                    reading = asyncio.create_task(socket.recv())
                    for record in data:
                        if record.get("T") == "error":
                            raise ProviderUnavailable
                        if record.get("T") == "subscription":
                            self.confirmed = {canonical(symbol) for symbol in
                                              set(record.get("trades", [])) & set(record.get("bars", []))} - {None}
                            self.announce("connected")
                        event = provider_event(record)
                        if not event or event["symbol"] not in self.confirmed:
                            continue
                        if event["type"] == "trade":
                            prior = self.trade_batch.get(event["symbol"])
                            if not prior or timestamp(event["at"]) >= timestamp(prior["at"]):
                                self.trade_batch[event["symbol"]] = event
                            if not self.flush:
                                self.flush = asyncio.get_running_loop().call_later(.2, self.flush_quotes)
                        else:
                            self.broadcast(event)
        finally:
            reading.cancel()
            changed.cancel()
            await asyncio.gather(reading, changed, return_exceptions=True)

    def history(self, symbol, clock):
        if not self.enabled:
            return None
        calendar = session_status(clock)
        selected = session(calendar["ny_date"])
        prior = CALENDAR.previous_session(selected)
        end = min(clock, CALENDAR.session_close(selected))
        feed = self.feed
        if feed == "delayed_sip":
            end = min(clock - timedelta(minutes=15), end)
            feed = "sip"
        start = CALENDAR.session_open(prior)
        if end <= start:
            return None
        params = {"start": iso(start), "end": iso(end), "timeframe": "1Min", "feed": feed,
                  "adjustment": "raw", "limit": 10000}
        bars, previous = {}, {}
        try:
            response = self.rest.get(f"https://data.alpaca.markets/v2/stocks/{alpaca_symbol(symbol)}/bars", params=params)
            response.raise_for_status()
            for item in (response.json().get("bars") or []):
                event = provider_event({**item, "S": symbol, "T": "b"})
                if not event:
                    continue
                if event["ny_date"] == calendar["ny_date"]:
                    bars[event["bar"]["time"]] = event["bar"]
                elif event["ny_date"] == prior.date().isoformat():
                    previous[event["bar"]["time"]] = event["bar"]["close"]
        except (httpx.HTTPError, ValueError, TypeError):
            return None
        ordered = [bars[key] for key in sorted(bars)]
        newest = iso(datetime.fromtimestamp(ordered[-1]["time"], timezone.utc)) if ordered else None
        return {"symbol": symbol, "source": "Alpaca " + FEEDS[self.feed], "feed": self.feed,
                "replay": False, "simulated": False, "status": "delayed" if self.feed == "delayed_sip" else
                "historical" if is_open(clock) else "closed", "session": calendar, "session_open": calendar["open"],
                "market_at": newest, "ny_date": calendar["ny_date"], "bars": ordered,
                "previous_close": previous[max(previous)] if previous else None,
                "adjustment": "raw regular-session bars"}
