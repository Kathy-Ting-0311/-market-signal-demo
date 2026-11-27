import asyncio
import json
import os
import tempfile
import unittest
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import create_app

import httpx

from backend.stream import MarketStream

BEFORE = "2025-07-07T15:59:00Z"
AFTER = "2025-07-07T16:00:00Z"  # midnight HKT, same New York session
PRIOR = "2025-07-03T16:59:00Z"  # early close before Independence Day


def bar(stamp, close):
    return {"t": stamp, "o": close - 1, "h": close + 1, "l": close - 2, "c": close, "v": 100}


class FakeSocket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.messages = []
        self.active = set()

    async def send(self, text):
        message = json.loads(text)
        self.messages.append(message)
        action = message["action"]
        if action == "auth":
            await self.push({"T": "success", "msg": "authenticated"})
            return
        symbols = set(message["bars"])
        self.active = self.active | symbols if action == "subscribe" else self.active - symbols
        await self.push({"T": "subscription", "bars": sorted(self.active), "trades": sorted(self.active)})

    async def push(self, record):
        await self.events.put(json.dumps([record]))

    async def recv(self):
        message = await self.events.get()
        if isinstance(message, Exception):
            raise message
        return message


class StreamEndpoint(unittest.TestCase):
    def test_scoped_websocket_and_unavailable_feed(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,
                {"TAVRENIQ_USER": "owner", "TAVRENIQ_PASSWORD": "test-password"}):
            app = create_app(directory + "/stream.sqlite3", replay=True, stream=MarketStream("iex", "", ""))
            with TestClient(app) as client:
                ticket = client.get("/api/market/stream-ticket", auth=("owner", "test-password")).json()["ticket"]
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect("/api/market/stream"):
                        self.fail("An anonymous connection must not receive a feed.")
                with client.websocket_connect("/api/market/stream", subprotocols=["tavreniq", "ticket." + ticket]) as socket:
                    self.assertEqual(socket.receive_json()["phase"], "unavailable")
                    socket.send_json({"symbols": ["SPY"]})
                    self.assertEqual(socket.receive_json()["feed"], "iex")
                    socket.send_json({"symbols": ["NOT-SAVED"]})
                    with self.assertRaises(WebSocketDisconnect):
                        socket.receive_json()


class Streaming(unittest.IsolatedAsyncioTestCase):
    async def test_shared_subscriptions_correction_reconnect_and_session_backfill(self):
        first, second = FakeSocket(), FakeSocket()
        sockets = deque([first, second])

        @asynccontextmanager
        async def provider(url, **_options):
            self.assertTrue(url.endswith("/iex"))
            yield sockets.popleft()

        hub = MarketStream("iex", "fixture-key", "fixture-secret", connector=provider)
        self.addAsyncCleanup(hub.close)
        client = hub.register()

        async def until(predicate):
            while True:
                event = await asyncio.wait_for(client.get(), timeout=4)
                if predicate(event):
                    return event

        hub.subscribe(client, ["SPY"])
        await until(lambda event: event.get("phase") == "connected" and event["symbols"] == ["SPY"])
        await first.push({"T": "b", "S": "SPY", **bar(BEFORE, 600)})
        await first.push({"T": "u", "S": "SPY", **bar(BEFORE, 602)})
        original = await until(lambda event: event["type"] == "bar")
        corrected = await until(lambda event: event.get("correction"))
        self.assertEqual(original["bar"]["time"], corrected["bar"]["time"])
        self.assertEqual(corrected["bar"]["close"], 602)
        hub.subscribe(client, ["NVDA"])
        await until(lambda event: event.get("phase") == "connected" and event["symbols"] == ["NVDA"])
        self.assertIn("unsubscribe", {message["action"] for message in first.messages})
        await first.push({"T": "t", "S": "SPY", "p": 999, "t": AFTER})
        await first.push({"T": "t", "S": "NVDA", "p": 130, "t": AFTER})
        trade = await until(lambda event: event["type"] == "trade")
        self.assertEqual(trade["symbol"], "NVDA")
        await first.events.put(OSError("test disconnect"))
        await until(lambda event: event.get("phase") == "reconnecting")
        await until(lambda event: event.get("phase") == "connected" and event["epoch"] == 2)
        self.assertEqual(second.active, {"NVDA"})
        hub.unregister(client)

        def bars(request):
            self.assertEqual(request.url.params["feed"], "iex")
            self.assertEqual(request.url.params["adjustment"], "raw")
            return httpx.Response(200, json={"bars": [bar(PRIOR, 595), bar(BEFORE, 600), bar(AFTER, 601)]})

        hub.rest.close()
        hub.rest = httpx.Client(transport=httpx.MockTransport(bars))
        clock = datetime.fromisoformat("2025-07-07T16:02:00+00:00")
        history = hub.history("SPY", clock)
        self.assertEqual(history["previous_close"], 595)
        self.assertEqual(history["ny_date"], "2025-07-07")
        self.assertEqual(len(history["bars"]), 2)
        hk = ZoneInfo("Asia/Hong_Kong")
        self.assertNotEqual(*(datetime.fromtimestamp(item["time"], hk).date() for item in history["bars"]))
