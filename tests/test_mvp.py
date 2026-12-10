import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.broker import BrokerError, Simulation
from backend.market import CALENDAR, Market, REPLAY_DAY, iso, now, session, session_status, synthetic
from backend.research import chronological_splits, model_data
from backend.valuation import flow_adjusted_return, fx_at

ACTION = {"X-Tavreniq-Action": "1"}
ANSWERS = dict(goal="growth", horizon="long", withdrawal=5000, funds=50000, emergency="high",
               essentials="no", drawdown="high", scenario="buy", history="some", frequency="few",
               products="funds", limit="used")


class LostResponse(Simulation):
    def __init__(self, store, market):
        super().__init__(store, market)
        self.sent = []
        self.lookups = []

    def submit(self, draft, client_id):
        self.sent.append(client_id)
        raise BrokerError("Response timed out after the brokerage accepted the order.")

    def lookup(self, details, record):
        client_id = record["client_order_id"]
        self.lookups.append(client_id)
        return None if len(self.lookups) == 1 else {"status": "open", "brokerage_id": "original-broker-id"}


class MVP(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        directory = resources.enter_context(tempfile.TemporaryDirectory())
        # Pin the deployment switch so a developer .env that opts in cannot change test meaning.
        resources.enter_context(patch.dict("os.environ", {
            "TAVRENIQ_AUTO_TRADE": "false", "TAVRENIQ_AUTO_TRADE_DRY_RUN": "true"}))
        self.app = create_app(str(Path(directory) / "test.sqlite3"), replay=True)
        self.client = resources.enter_context(TestClient(self.app))

    def questionnaire(self, answers=ANSWERS):
        response = self.client.post("/api/questionnaire", json=answers, headers=ACTION)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["assessment"]

    def new_draft(self):
        response = self.client.post("/api/drafts", headers=ACTION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNotNone(response.json()["draft"], response.text)
        return response.json()["draft"]

    def test_data_mode_switch_toggles_replay(self):
        self.assertTrue(self.client.get("/api/config").json()["replay"])

        with patch.dict("os.environ", {"TAVRENIQ_AUTO_SIGNALS": "false"}):
            switched = self.client.post("/api/data-mode", json={"replay": False}, headers=ACTION)
            self.assertEqual(switched.status_code, 200, switched.text)
            self.assertFalse(switched.json()["replay"])
            self.assertFalse(self.client.get("/api/config").json()["replay"])

            restored = self.client.post("/api/data-mode", json={"replay": True}, headers=ACTION)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertTrue(restored.json()["replay"])
            self.assertTrue(self.client.get("/api/config").json()["replay"])

        invalid = self.client.post("/api/data-mode", json={"replay": "no"}, headers=ACTION)
        self.assertEqual(invalid.status_code, 422, invalid.text)

    def test_allocation_projection_is_forward_simulation(self):
        self.questionnaire()
        projection = self.client.get("/api/allocation").json()["projection"]
        self.assertIsNotNone(projection)
        self.assertEqual(projection["horizon_days"], 252)
        self.assertGreater(projection["start"], 0)
        self.assertAlmostEqual(projection["fan"][0]["median"], projection["start"])
        self.assertEqual(projection["fan"][-1]["day"], 252)
        self.assertAlmostEqual(projection["risk"]["var_95"], -projection["annual"]["p05"])
        self.assertLessEqual(projection["annual"]["p05"], projection["annual"]["median"])
        self.assertLessEqual(projection["annual"]["median"], projection["annual"]["p95"])
        self.assertGreater(projection["annual"]["volatility"], 0)
        self.assertEqual(len(projection["histogram"]["edges"]), len(projection["histogram"]["counts"]) + 1)
        self.assertGreater(sum(projection["histogram"]["counts"]), 0)

    def test_projection_parameters_are_configurable(self):
        self.questionnaire()
        with patch.dict("os.environ", {"TAVRENIQ_PROJECTION_PATHS": "50",
                                       "TAVRENIQ_PROJECTION_HORIZON": "20",
                                       "TAVRENIQ_PROJECTION_START": "1234"}):
            projection = self.client.get("/api/allocation").json()["projection"]
        self.assertEqual(projection["paths"], 50)
        self.assertEqual(projection["horizon_days"], 20)
        self.assertEqual(projection["start"], 1234.)
        self.assertEqual(projection["fan"][-1]["day"], 20)

    def test_questionnaire_amounts_and_withdrawal_floor(self):
        no_withdrawal = self.questionnaire({**ANSWERS, "withdrawal": 0})
        cash_need = self.questionnaire({**ANSWERS, "withdrawal": 20000})
        self.assertLess(no_withdrawal["constraints"]["cash_floor"], cash_need["constraints"]["cash_floor"])
        self.assertGreater(no_withdrawal["constraints"]["equity_cap"], cash_need["constraints"]["equity_cap"])
        report = self.client.get("/api/allocation").json()
        weights = report["weights"]
        self.assertIsNone(report["fallback"])
        self.assertAlmostEqual(sum(weights.values()), 1)
        self.assertGreaterEqual(weights["USD"], .40)
        self.assertLessEqual(weights["SPY"] + weights["VXUS"], .35 + 1e-7)
        value = self.client.get("/api/portfolio").json()["value"]
        for row in report["allocation"]:
            self.assertAlmostEqual(row["target_amount"], weights[row["symbol"]] * value)
        bad = self.client.post("/api/questionnaire", json={**ANSWERS, "withdrawal": 60000}, headers=ACTION)
        self.assertEqual(bad.status_code, 422)
        self.assertIn("withdrawal", bad.json()["errors"])
        self.questionnaire({**ANSWERS, "withdrawal": 49000})
        reduction = self.new_draft()
        self.assertEqual(reduction["side"], "sell")
        self.assertIn("Cash floor", reduction["reason"])
        self.assertGreater(reduction["post_trade"]["USD"], .80)

    def test_market_bars_replay_early_close_and_cached_failure(self):
        base = "/api/market/bars?symbol=SPY"
        minute = self.client.get(base).json()
        daily = self.client.get(base + "&range=1mo&interval=1d").json()
        self.assertTrue(minute["replay"] and minute["simulated"])
        self.assertEqual(len(minute["bars"]), 210)
        self.assertEqual(minute["market_at"], "2025-11-28T17:59:00Z")
        self.assertEqual(daily["market_at"], "2025-11-28T18:00:00Z")
        self.assertFalse(CALENDAR.is_session(date(2025, 11, 27)))
        self.assertGreater(len(daily["bars"]), 15)
        self.assertEqual(self.client.get(base + "&interval=1d").status_code, 422)
        self.assertEqual(self.client.get(base.replace("SPY", "NVDA")).json()["symbol"], "NVDA")
        yahoo = Market(False)
        self.addCleanup(yahoo.pool.shutdown)
        frame = synthetic("SPY", "1m")
        cached_at = now() - timedelta(days=1)
        yahoo.cache["SPY", "1m"] = (frame, cached_at)
        with patch.object(yahoo, "fetch", side_effect=ValueError("unavailable")):
            cached = yahoo.bars("SPY", "1d", "1m")
        self.assertEqual(cached["status"], "cached")
        self.assertEqual(cached["market_at"], minute["market_at"])
        self.assertEqual(cached["fetched_at"], iso(cached_at))
        self.assertEqual(cached["source"], "Yahoo Finance")

    def test_model_purges_forecast_windows_and_reports_baselines(self):
        frame = synthetic("SPY", "1d")
        data = model_data(frame)
        train, valid, test, (validation_start, test_start) = chronological_splits(data)
        self.assertTrue((train.end < validation_start).all())
        self.assertTrue((valid.end < test_start).all())
        self.assertEqual(test.index[0], test_start)
        idx = 300
        self.assertAlmostEqual(data.actual.iloc[idx], frame.Close.iloc[idx + 3] / frame.Open.iloc[idx + 1] - 1)
        signal = next(s for s in self.client.get("/api/signals").json() if s["symbol"] == "SPY")
        self.assertEqual(signal["action"], "Buy")
        self.assertEqual(signal["start"], "2025-12-01T14:30:00Z")
        self.assertEqual(signal["end"], "2025-12-03T21:00:00Z")
        backtest = self.client.get("/api/backtests").json()["SPY"]
        self.assertEqual(backtest["samples"], len(test))
        self.assertEqual(backtest["hold_trades"], 1)
        self.assertAlmostEqual(backtest["zero_mae"], test.actual.abs().mean())
        self.assertAlmostEqual(backtest["always_up"], (test.actual > 0).mean())
        self.assertEqual(session(REPLAY_DAY).date(), REPLAY_DAY)

    def test_order_requires_approval_expires_and_fills_once(self):
        self.questionnaire()
        expired = self.new_draft()
        with self.app.state.store.connection(write=True) as db:
            db.execute("UPDATE drafts SET expires_at=? WHERE id=?", (iso(now() - timedelta(seconds=1)), expired["id"]))
        old_route = f"/api/drafts/{expired['id']}/approve"
        self.assertEqual(self.client.post(old_route, headers=ACTION).status_code, 409)
        draft = self.new_draft()
        approve = f"/api/drafts/{draft['id']}/approve"
        before = self.client.get("/api/portfolio").json()
        self.assertEqual(draft["symbol"], "SPY")
        self.assertEqual(draft["side"], "buy")
        self.assertEqual(self.client.post(approve).status_code, 403)
        self.assertEqual(self.client.get("/api/orders").json(), [])
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: self.client.post(approve, headers=ACTION), range(2)))
        self.assertTrue(all(response.status_code == 200 for response in responses))
        self.assertEqual(len({response.json()["client_order_id"] for response in responses}), 1)
        self.assertEqual(self.client.get("/api/orders").json()[0]["status"], "open")
        self.assertIsNone(self.client.post("/api/drafts", headers=ACTION).json()["draft"])
        with patch("backend.broker.now", return_value=now() + timedelta(seconds=3)):
            records = self.client.get("/api/orders").json()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "filled")
        self.assertEqual(records[0]["filled_qty"], draft["quantity"])
        after = self.client.get("/api/portfolio").json()
        self.assertAlmostEqual(before["cash"] - after["cash"], draft["estimated_amount"])
        start = next(p["quantity"] for p in before["positions"] if p["symbol"] == "SPY")
        end = next(p["quantity"] for p in after["positions"] if p["symbol"] == "SPY")
        self.assertEqual(end - start, draft["quantity"])
        self.assertAlmostEqual(after["daily_pnl"], before["daily_pnl"])
        self.assertEqual(self.client.post(approve, headers=ACTION).json()["status"], "filled")

    def test_auto_trade_is_off_and_needs_server_opt_in(self):
        self.questionnaire()
        state = self.client.get("/api/auto-trade").json()
        self.assertFalse(state["deployment_enabled"])
        self.assertFalse(state["available"])
        self.assertFalse(state["enabled"])
        self.assertTrue(state["dry_run"])
        self.assertEqual(state["events"], [])
        response = self.client.post("/api/auto-trade", json={"enabled": True}, headers=ACTION)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.post("/api/auto-trade").status_code, 403)

    def test_auto_trade_dry_run_records_and_halt_stops_it(self):
        self.questionnaire()
        with patch.dict("os.environ", {"TAVRENIQ_AUTO_TRADE": "true", "TAVRENIQ_AUTO_TRADE_MAX_NOTIONAL": "25000"}):
            state = self.client.post("/api/auto-trade", json={"enabled": True}, headers=ACTION).json()
            self.assertTrue(state["available"])
            self.assertTrue(state["enabled"])
            self.assertTrue(state["dry_run"])
            self.assertEqual(state["limits"]["max_notional"], 25000)
            result = self.client.post("/api/auto-trade/run", headers=ACTION).json()
            self.assertEqual(result["result"]["outcome"], "dry_run")
            self.assertEqual(result["result"]["draft"]["symbol"], "SPY")
            self.assertEqual(self.client.get("/api/orders").json(), [])
            event = result["state"]["events"][0]
            self.assertEqual(event["outcome"], "dry_run")
            self.assertEqual(event["symbol"], "SPY")
            self.assertEqual(event["notional"], result["result"]["draft"]["notional"])
            halted = self.client.post("/api/auto-trade/halt", headers=ACTION).json()
            self.assertTrue(halted["halted"])
            self.assertFalse(halted["enabled"])
            self.assertEqual(halted["halt_reason"], "Stopped by the account owner.")
            self.assertEqual(self.client.post("/api/auto-trade/run", headers=ACTION).json()["result"]["reason"], "halted")
            self.assertEqual(self.client.post("/api/auto-trade", json={"enabled": True}, headers=ACTION).status_code, 409)
            resumed = self.client.post("/api/auto-trade/resume", headers=ACTION).json()
            self.assertFalse(resumed["halted"])
            self.assertFalse(resumed["enabled"])

    def test_auto_trade_per_order_limit_blocks_submission(self):
        self.questionnaire()
        with patch.dict("os.environ", {"TAVRENIQ_AUTO_TRADE": "true", "TAVRENIQ_AUTO_TRADE_MAX_NOTIONAL": "100"}):
            self.client.post("/api/auto-trade", json={"enabled": True, "dry_run": False}, headers=ACTION)
            result = self.client.post("/api/auto-trade/run", headers=ACTION).json()
            self.assertEqual(result["result"]["outcome"], "blocked")
            self.assertEqual(result["result"]["reason"], "max_notional")
            self.assertEqual(self.client.get("/api/orders").json(), [])
            self.assertEqual(result["state"]["usage"]["submitted"], 0)
            self.assertEqual(result["state"]["events"][0]["reason"], "max_notional")

    def test_auto_trade_submits_once_and_tags_the_order(self):
        self.questionnaire()
        with patch.dict("os.environ", {"TAVRENIQ_AUTO_TRADE": "true"}):
            self.client.post("/api/auto-trade", json={"enabled": True, "dry_run": False}, headers=ACTION)
            result = self.client.post("/api/auto-trade/run", headers=ACTION).json()
            self.assertEqual(result["result"]["outcome"], "submitted")
            orders = self.client.get("/api/orders").json()
            self.assertEqual(len(orders), 1)
            self.assertTrue(orders[0]["auto"])
            self.assertEqual(orders[0]["status"], "open")
            self.assertEqual(result["state"]["usage"]["submitted"], 1)
            self.assertAlmostEqual(result["state"]["usage"]["submitted_notional"], orders[0]["estimated_amount"])
            again = self.client.post("/api/auto-trade/run", headers=ACTION).json()
            self.assertEqual(again["result"]["outcome"], "skipped")
            self.assertEqual(again["result"]["reason"], "no_draft")
            self.assertEqual(len(self.client.get("/api/orders").json()), 1)
            self.client.post("/api/auto-trade", json={"enabled": False}, headers=ACTION)
            self.assertEqual(self.client.post("/api/auto-trade/run", headers=ACTION).json()["result"]["reason"], "not_enabled")

    def test_auto_trade_waiting_signal_needs_opt_in(self):
        self.questionnaire()
        store = self.app.state.store
        trader = self.app.state.auto_trader
        with store.connection() as db:
            scope = db.execute("SELECT scope FROM profiles LIMIT 1").fetchone()[0]
        draft = {"id": "waiting-signal-test", "symbol": "SPY", "side": "buy", "quantity": 1,
                 "limit_price": 100., "trigger": "routine_drift", "review_status": "waiting_signal"}

        def profile(_scope):
            return {"assessment": {}}

        def plan(_scope, _saved, _records):
            return {"draft": draft, "status": "waiting_signal"}

        with patch.dict("os.environ", {"TAVRENIQ_AUTO_TRADE": "true"}):
            trader.configure(scope, {"enabled": True, "dry_run": True})
            result = trader.run(scope, self.app.state.market, self.app.state.trading, profile, plan, lambda: {})
            self.assertEqual(result["outcome"], "blocked")
            self.assertEqual(result["reason"], "signal_not_ready")
            with patch.dict("os.environ", {"TAVRENIQ_AUTO_TRADE_ALLOW_WAITING_SIGNAL": "true"}):
                result = trader.run(scope, self.app.state.market, self.app.state.trading, profile, plan, lambda: {})
                self.assertEqual(result["outcome"], "dry_run")
                self.assertEqual(result["draft"]["symbol"], "SPY")

    def test_tolerance_and_partial_sale_fund_review(self):
        self.questionnaire({**ANSWERS, "withdrawal": 1000, "funds": 10000})
        engine = self.app.state.trading
        target = self.client.get("/api/allocation").json()["weights"]

        def snapshot(cash, quantities, power=None, active=()):
            return {"account": engine.broker.account, "cash": cash, "buying_power": cash if power is None else power,
                    "value": cash + sum(100 * q for q in quantities.values()), "daily_pnl": 0, "active": list(active),
                    "positions": [{"symbol": symbol, "quantity": q, "price": 100, "value": 100 * q}
                                  for symbol, q in quantities.items()]}

        def review():
            response = self.client.post("/api/drafts", headers=ACTION)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        record = snapshot(target["USD"] * 10000, {s: 100 * target[s] for s in ("SPY", "VXUS", "BND")})
        quote = {"price": 100, "timestamp": iso(now()), "source": "Broker fixture"}
        with patch.object(engine.broker, "snapshot", side_effect=lambda _: record), patch.object(engine.broker, "quote", return_value=quote):
            self.assertEqual(review()["status"], "within_range")
            record = snapshot(1000, {"BND": 70, "SPY": 20})
            hard = review()
            self.assertEqual(hard["status"], "hard_breach")
            self.assertEqual(hard["draft"]["quantity"], 5)
            self.assertEqual(hard["draft"]["symbol"], "BND")  # Its Replay Ridge signal is Wait.
            self.assertEqual(review()["draft"]["id"], hard["draft"]["id"])
            order = {"symbol": "BND", "quantity": 5, "filled_qty": 2, "status": "partially_filled",
                     "side": "sell", "limit_price": 100, "client_order_id": "partial-fixture"}
            record = snapshot(1200, {"BND": 68, "SPY": 20}, active=[order])
            pending = review()
            self.assertIsNone(pending["draft"])
            self.assertEqual(pending["status"], "pending")
            self.assertEqual(pending["projected_breaches"], [])
            bnd = next(row for row in pending["allocation"] if row["symbol"] == "BND")
            self.assertAlmostEqual(bnd["current"], .68)
            self.assertAlmostEqual(bnd["after_outstanding"], .65)
            record = snapshot(1500, {"BND": 65, "SPY": 20}, power=300)
            purchase = review()["draft"]
            self.assertEqual((purchase["side"], purchase["quantity"]), ("buy", 3))
            self.assertNotEqual(hard["draft"]["id"], purchase["id"])

    def test_hkt_sessions_waiting_bars_and_submission_gate(self):
        hk = ZoneInfo("Asia/Hong_Kong")
        for day, start, finish in (("2025-07-07", "21:30", "04:00"), ("2025-02-03", "22:30", "05:00")):
            label = session(day)
            record = session_status(CALENDAR.session_open(label))
            opening = pd.Timestamp(record["opens_at"]).tz_convert(hk)
            closing = pd.Timestamp(record["closes_at"]).tz_convert(hk)
            self.assertEqual(opening.strftime("%H:%M"), start)
            self.assertEqual(closing.strftime("%H:%M"), finish)
            self.assertEqual(closing.date(), opening.date() + timedelta(days=1))
        summer = session("2025-07-07")
        opening, closing = CALENDAR.session_open(summer), CALENDAR.session_close(summer)
        index = pd.date_range(opening, closing, freq="min", inclusive="left")
        frame = synthetic("SPY", "1m").iloc[[0] * len(index)].set_axis(index)
        yahoo = Market(False)
        self.addCleanup(yahoo.pool.shutdown)
        with patch.object(yahoo, "read", return_value=(frame.iloc[:-6], closing, True)), patch.object(yahoo, "clock", return_value=closing - timedelta(seconds=30)):
            bars = yahoo.bars("SPY", "1d", "1m")
        self.assertTrue(bars["session_open"])
        self.assertEqual(bars["status"], "cached")
        self.assertEqual(bars["ny_date"], "2025-07-07")
        self.assertEqual(len(bars["bars"]), 384)
        self.assertNotEqual(datetime.fromtimestamp(bars["bars"][0]["time"], hk).date(),
                            datetime.fromtimestamp(bars["bars"][-1]["time"], hk).date())
        holiday = pd.Timestamp("2025-11-27T17:00:00Z")
        early_close = pd.Timestamp("2025-11-28T18:00:00Z")
        self.assertEqual(session_status(holiday)["next_open"], "2025-11-28T14:30:00Z")
        self.assertFalse(session_status(early_close)["open"])
        self.questionnaire()
        market = self.app.state.market
        with patch.object(market, "execution_clock", return_value=early_close):
            draft = self.new_draft()
            path = f"/api/drafts/{draft['id']}/approve"
            self.assertEqual(self.client.post(path, headers=ACTION).status_code, 409)
        self.assertEqual(self.client.get("/api/orders").json(), [])
        with patch.object(market, "clock", return_value=pd.Timestamp("2025-12-01T22:00:00Z")):
            signal = self.app.state.refresh_signals()["SPY"]
            self.assertEqual(signal["status"], "waiting_daily")
            original = market.read

            def completed_bars(symbol, interval):
                frame, fetched, healthy = original(symbol, interval)
                if interval == "1d" and symbol != "HKD=X":
                    complete = frame.tail(1).set_axis(pd.DatetimeIndex(["2025-12-01T21:00:00Z"]))
                    frame = pd.concat([frame, complete])
                return frame, fetched, healthy

            with patch.object(market, "read", side_effect=completed_bars):
                ready = self.app.state.refresh_signals()["SPY"]
                self.assertEqual(ready["status"], "ready")
                self.assertEqual(ready["ny_start"], "2025-12-02")
                self.assertEqual(self.app.state.refresh_signals()["SPY"]["generated_at"], ready["generated_at"])

    def test_hkd_goal_recomputes_and_stale_fx_blocks(self):
        market = self.app.state.market
        quote = market.fx()
        with patch.object(market, "fx", return_value={**quote, "rate": 8.}):
            self.questionnaire({**ANSWERS, "withdrawal": 320000, "withdrawal_currency": "HKD"})
            original = self.client.get("/api/portfolio").json()
        with patch.object(market, "fx", return_value={**quote, "rate": 7.8}):
            updated = self.client.get("/api/portfolio").json()
        self.assertEqual(original["assessment"]["withdrawal"]["usd_required"], 40000)
        self.assertGreater(updated["review"]["target_version"], original["review"]["target_version"])
        self.assertAlmostEqual(updated["review"]["cash_required_usd"], 320000 / 7.8)
        self.assertEqual(updated["review"]["status"], "hard_breach")
        self.assertEqual(updated["draft"]["trigger"], "hard_limit")
        with patch.object(market, "fx", return_value={**quote, "rate": 7.8, "status": "stale"}):
            waiting = self.client.get("/api/portfolio").json()
            self.assertEqual(waiting["fx"]["status"], "stale")
            self.assertEqual(waiting["cash"], updated["cash"])
            self.assertEqual(waiting["review"]["status"], "waiting_fx")
            self.assertIsNone(waiting["draft"])
            self.assertEqual(waiting["assessment"]["withdrawal"]["usd_required"], 320000 / 7.8)
            self.assertEqual(self.client.post(f"/api/drafts/{updated['draft']['id']}/approve", headers=ACTION).status_code, 409)
        start = pd.Timestamp("2025-02-03T14:30:00Z")
        end = start + timedelta(hours=2)
        self.assertAlmostEqual(flow_adjusted_return(start, end, 100, 160, [(start + timedelta(hours=1), 50)]), .08)
        rates = pd.Series([7.8, 7.9], index=pd.DatetimeIndex([start, end]))
        self.assertEqual(fx_at(rates, start + timedelta(hours=1)), 7.8)

    def test_rebalance_comparison_uses_common_held_out_sessions(self):
        self.questionnaire()
        result = self.client.get("/api/rebalance/backtest").json()
        self.assertGreater(result["sessions"], 20)
        self.assertEqual(set(result["strategies"]), {"scheduled", "tolerance", "ridge"})
        self.assertEqual(result["external_flows_usd"], 0)
        for summary in result["strategies"].values():
            self.assertIsNotNone(summary["hkd"])
            self.assertGreater(summary["trades"], 0)
            self.assertLessEqual(summary["outside_limits"], result["sessions"])

    def test_onboarding_progress_and_hypothetical_apple_are_guarded(self):
        self.assertFalse(self.client.get("/api/config").json()["onboarding_complete"])
        for route in ("/api/portfolio", "/api/allocation", "/api/orders"):
            self.assertEqual(self.client.get(route).status_code, 409)
        denied = self.client.post("/api/drafts/old/approve", headers=ACTION)
        self.assertEqual(denied.status_code, 409)
        saved = self.client.post("/api/questionnaire/progress", headers=ACTION,
                                 json={"answers": {"goal": "growth"}, "step": 1})
        self.assertEqual(saved.status_code, 200, saved.text)
        resumed = self.client.get("/api/questionnaire").json()
        self.assertEqual((resumed["step"], resumed["answers"]), (1, {"goal": "growth"}))
        self.assertFalse(self.client.get("/api/config").json()["onboarding_complete"])
        invalid = self.client.post("/api/questionnaire", headers=ACTION, json={"goal": "growth"})
        self.assertEqual(invalid.status_code, 422)
        self.questionnaire()
        self.assertTrue(self.client.get("/api/config").json()["onboarding_complete"])
        self.assertEqual(self.client.get("/api/questionnaire").json()["step"], 0)
        self.assertEqual(self.client.get("/api/assets/search?q=Apple").json()[0]["symbol"], "AAPL")
        self.assertEqual(self.client.get("/api/market/bars?symbol=AAPL").status_code, 200)
        added = self.client.post("/api/assets/analysis", headers=ACTION, json={"symbol": "AAPL", "selected": True})
        self.assertEqual(added.status_code, 200, added.text)
        current = self.client.get("/api/allocation").json()
        response = self.client.post("/api/allocation/analyze", headers=ACTION,
                                    json={"mode": "fixed", "symbol": "AAPL", "weight": .05})
        self.assertEqual(response.status_code, 200, response.text)
        comparison = response.json()
        self.assertAlmostEqual(comparison["custom"]["weights"]["AAPL"], .05)
        for symbol, weight in current["weights"].items():
            self.assertAlmostEqual(comparison["baseline"]["weights"][symbol], weight)
        self.assertIn("permits ETFs", comparison["restrictions"][0])
        denied = self.client.post(f"/api/allocation/analyses/{comparison['id']}/activate", headers=ACTION)
        self.assertEqual(denied.status_code, 422)
        self.assertEqual(self.client.get("/api/allocation").json()["allocation_id"], current["allocation_id"])
        self.assertEqual(self.client.get("/api/orders").json(), [])

    def test_returns_calendar_separates_deposits_zero_and_missing(self):
        self.questionnaire()
        from backend.performance import PerformanceHistory
        balances = {date(2025, 11, 24): 10000, date(2025, 11, 25): 11000, date(2025, 11, 26): 11000}
        flows = [{"timestamp": "2025-11-25T17:00:00Z", "amount": 1000.}]
        with patch.object(PerformanceHistory, "replay_series", return_value=(balances, flows)):
            data = self.client.get("/api/portfolio/returns?month=2025-11").json()
            days = {item["date"]: item for item in data["days"]}
            deposit = days["2025-11-25"]["record"]
            self.assertEqual((deposit["net_flows"], deposit["pnl"], deposit["return_usd"]), (1000, 0, 0))
            self.assertEqual(deposit["ending_equity"] - deposit["beginning_equity"], 1000)
            self.assertEqual(days["2025-11-26"]["status"], "recorded")
            self.assertEqual(days["2025-11-26"]["record"]["pnl"], 0)
            self.assertEqual(days["2025-11-24"]["status"], "missing")
            self.assertEqual(days["2025-11-27"]["status"], "closed")
            saved = self.client.post("/api/portfolio/goal", headers=ACTION,
                                     json={"amount": 12000, "currency": "USD", "target_date": "2026-02-01"})
            self.assertEqual(saved.status_code, 200, saved.text)
            progress = self.client.get("/api/portfolio/goal").json()
            self.assertEqual(progress["goal"]["amount"] - deposit["ending_equity"], 1000)
            self.assertEqual(progress["cumulative"]["amount_usd"], 0)

    def test_notification_review_deduplicates_and_revalidates_expired_preview(self):
        self.assertEqual(self.client.get("/api/notifications").status_code, 409)
        self.questionnaire({**ANSWERS, "withdrawal": 49000})
        portfolio = self.client.get("/api/portfolio").json()
        draft = portfolio["draft"]
        self.assertEqual(draft["side"], "sell")
        self.client.get("/api/portfolio")
        items = self.client.get("/api/notifications").json()["items"]
        risk, = [item for item in items if item["event_type"] == "risk_breach"]
        ready, = [item for item in items if item["event_type"] == "draft_ready"]
        self.assertEqual(risk["payload"]["draft_id"], draft["id"])
        path = f"/api/notifications/{ready['id']}/review"
        review = self.client.get(path).json()
        self.assertEqual(review["state"], "current")
        preview = review["portfolio"]["draft"]
        self.assertEqual(preview["id"], draft["id"])
        amounts = preview["constraints_review"]
        self.assertGreater(amounts["cash_after"], 0)
        self.assertAlmostEqual(amounts["cash_before"] - preview["estimated_amount"], amounts["cash_after"], delta=.02)

        store = self.app.state.trading.store
        with store.connection(write=True) as db:
            db.execute("UPDATE drafts SET expires_at=? WHERE id=?", (iso(now() - timedelta(seconds=1)), draft["id"]))
        stale = self.client.get(path).json()
        self.assertEqual(stale["state"], "expired")
        self.assertNotEqual(stale["portfolio"]["draft"]["id"], draft["id"])
        self.assertEqual(self.client.post(f"/api/drafts/{draft['id']}/approve", headers=ACTION).status_code, 409)
        self.assertEqual(self.client.get("/api/orders").json(), [])
        items = self.client.get("/api/notifications").json()["items"]
        self.assertEqual(sum(item["event_type"] == "risk_breach" for item in items), 1)
        invalid, = [item for item in items if item["event_type"] == "draft_invalid"]
        self.assertEqual(invalid["payload"]["cause"], "expired")
        self.assertEqual(self.client.post(f"/api/notifications/{ready['id']}/read", headers=ACTION).status_code, 200)

    def test_shock_episode_pauses_draft_and_review_reports_recovery(self):
        self.questionnaire()
        draft = self.new_draft()
        clock = self.app.state.market.execution_clock()
        notifications = self.app.state.trading.notifications
        with self.app.state.store.connection() as db:
            scope = db.execute("SELECT scope FROM drafts WHERE id=?", (draft["id"],)).fetchone()[0]

        def observe(price, seconds):
            at = clock + timedelta(seconds=seconds)
            notifications.observe_shock(scope, {"at": iso(at), "ny_date": REPLAY_DAY.isoformat(),
                                               "symbol": draft["symbol"], "price": price},
                                        100, "fixture", at, True)

        observe(108, 0)
        observe(109, 1)
        items = self.client.get("/api/notifications").json()["items"]
        started, = [item for item in items if item["event_type"] == "shock_started"]
        self.assertEqual(started["payload"]["move"], .09)
        self.assertEqual(self.client.post(f"/api/drafts/{draft['id']}/approve", headers=ACTION).status_code, 409)
        observe(101, 2)
        review = self.client.get(f"/api/notifications/{started['id']}/review").json()
        self.assertEqual((review["state"], review["observation"]["cause"]), ("ended", "within_band"))
        self.assertEqual(self.client.get("/api/orders").json(), [])

    def test_filled_notification_waits_for_full_fill_and_persists_read(self):
        self.questionnaire()
        draft = self.new_draft()
        path = f"/api/drafts/{draft['id']}/approve"
        opened = self.client.post(path, headers=ACTION).json()
        reference = opened["brokerage_id"]
        broker = self.app.state.trading.broker
        real_snapshot = broker.snapshot
        partial = {"status": "partially_filled", "brokerage_id": reference,
                   "filled_qty": 1, "filled_avg_price": 680.}
        with patch.object(broker, "lookup", return_value=partial):
            self.assertEqual(self.client.get("/api/orders").json()[0]["status"], "partially_filled")
            self.assertEqual(self.client.get("/api/fill-notifications").json(), [])
            self.client.get("/api/orders")
            partial_alert, = [item for item in self.client.get("/api/notifications").json()["items"]
                              if item["event_type"] == "order_partial"]
            self.assertEqual((partial_alert["payload"]["filled"], partial_alert["payload"]["remaining_shares"]),
                             (1, draft["quantity"] - 1))
        full = {**partial, "status": "filled", "filled_qty": draft["quantity"], "filled_avg_price": 681.,
                "filled_at": iso(now() - timedelta(seconds=1)), "fees": .12}

        def stale(owner):
            snapshot = real_snapshot(owner)
            for position in snapshot["positions"]:
                if position["symbol"] == draft["symbol"]:
                    position["quantity"] = opened["position_before"]
            return snapshot

        with patch.object(broker, "lookup", return_value=full):
            self.assertEqual(self.client.get("/api/orders").json()[0]["status"], "filled")
        with patch.object(broker, "snapshot", side_effect=stale):
            self.assertIsNone(self.client.get("/api/fill-notifications").json()[0]["position_qty"])
        notifications = self.client.get("/api/fill-notifications").json()
        self.assertEqual(len(notifications), 1)
        fill = notifications[0]
        self.assertEqual((fill["filled_qty"], fill["filled_avg_price"], fill["fees"]), (draft["quantity"], 681., .12))
        self.assertEqual(fill["position_qty"], opened["position_before"] + draft["quantity"])
        self.assertEqual(self.client.post(f"/api/fill-notifications/{reference}/read", headers=ACTION).status_code, 200)
        self.client.get("/api/orders")
        self.assertEqual(self.client.get("/api/fill-notifications").json(), [])
        filled_alert, = [item for item in self.client.get("/api/notifications").json()["items"]
                         if item["event_type"] == "order_filled"]
        self.assertTrue(filled_alert["read_at"])
        self.assertEqual(filled_alert["payload"]["position"], fill["position_qty"])
        self.assertEqual(filled_alert["payload"]["average"], 681.)

    def test_custom_candidates_constraints_history_and_safe_activation(self):
        self.questionnaire({**ANSWERS, "history": "many", "frequency": "often", "products": "stock"})
        original = self.client.get("/api/allocation").json()
        assets = self.client.get("/api/assets/search?q=NVIDIA").json()
        self.assertEqual(assets[0]["symbol"], "NVDA")

        def select(kind, enabled):
            return self.client.post(f"/api/assets/{kind}", headers=ACTION, json={"symbol": "nvda", "selected": enabled})

        self.assertNotIn("NVDA", {row["symbol"] for row in select("watchlist", False).json()["watchlist"]})
        self.assertIn("NVDA", {row["symbol"] for row in select("watchlist", True).json()["watchlist"]})
        self.assertEqual(len(select("analysis", True).json()["analysis"]), 1)
        self.assertEqual(len(select("analysis", True).json()["analysis"]), 1)

        def analyze(**body):
            return self.client.post("/api/allocation/analyze", headers=ACTION, json=body)

        flexible = analyze(mode="optimize")
        self.assertEqual(flexible.status_code, 200, flexible.text)
        self.assertIn("NVDA", flexible.json()["custom"]["weights"])
        fixed = analyze(mode="fixed", symbol="NVDA", weight=.05)
        self.assertEqual(fixed.status_code, 200, fixed.text)
        detail = fixed.json()
        self.assertAlmostEqual(sum(detail["custom"]["weights"].values()), 1.)
        self.assertAlmostEqual(detail["custom"]["weights"]["NVDA"], .05)
        self.assertEqual(detail["constraints"]["caps"]["NVDA"], .05)
        over = analyze(mode="fixed", symbol="NVDA", weight=.06)
        self.assertIn("single-asset cap", over.json()["detail"])
        market = self.app.state.market
        read = market.read

        def short_history(symbol, interval):
            frame, fetched, usable = read(symbol, interval)
            return (frame.tail(30), fetched, usable) if symbol == "NVDA" and interval == "1d" else (frame, fetched, usable)

        with patch.object(market, "read", side_effect=short_history):
            missing = analyze(mode="fixed", symbol="NVDA", weight=.05)
        self.assertEqual(missing.status_code, 422)
        self.assertIn("Insufficient", missing.json()["detail"])
        self.assertEqual(self.client.get("/api/allocation").json()["allocation_id"], original["allocation_id"])
        broker = self.app.state.trading.broker
        with patch.object(broker, "submit", wraps=broker.submit) as submit:
            activated = self.client.post(f"/api/allocation/analyses/{detail['id']}/activate", headers=ACTION)
            self.assertEqual(activated.status_code, 200, activated.text)
            revised = self.client.get("/api/allocation").json()
            self.assertAlmostEqual(revised["weights"]["NVDA"], .05)
            next_draft = self.new_draft()
            submit.assert_not_called()
            self.assertEqual(self.client.get("/api/orders").json(), [])
            approved = self.client.post(f"/api/drafts/{next_draft['id']}/approve", headers=ACTION)
            self.assertEqual(approved.status_code, 200, approved.text)
            submit.assert_called_once()
        # Risk edits may replace an ineligible target but leave the approved order intact.
        self.questionnaire()
        restricted = self.client.get("/api/allocation").json()
        self.assertNotIn("NVDA", restricted["weights"])
        self.assertIn("permits ETFs", restricted["target_note"])
        self.assertEqual(self.client.get("/api/orders").json()[0]["client_order_id"], approved.json()["client_order_id"])

    def test_timeout_reconciles_same_approval_without_resubmitting(self):
        fake = LostResponse(self.app.state.store, self.app.state.market)
        self.app.state.trading.broker = fake
        self.questionnaire()
        draft = self.new_draft()
        path = f"/api/drafts/{draft['id']}/approve"
        first = self.client.post(path, headers=ACTION).json()
        self.assertEqual(first["status"], "pending_reconciliation")
        second = self.client.post(path, headers=ACTION).json()
        self.assertEqual(second["status"], "open")
        self.assertEqual(second["client_order_id"], first["client_order_id"])
        self.assertEqual(second["brokerage_id"], "original-broker-id")
        self.assertEqual(fake.sent, [first["client_order_id"]])
        self.assertEqual(fake.lookups, [first["client_order_id"]] * 2)


if __name__ == "__main__":
    unittest.main()
