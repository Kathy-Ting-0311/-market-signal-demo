import asyncio
import base64
import binascii
import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from secrets import compare_digest, token_bytes
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles

from .assets import DEFAULTS, LIMIT, canonical, result as asset_result, search
from .custom import AnalysisError, activated_report, activation_issues, public_analysis, run_analysis
from .auto_trade import AutoTrader
from .broker import MODES, Alpaca, Simulation
from .comparison import compare, convert_allocation_history
from .market import CALENDAR, PAIRS, ET, Market, completed, is_open, iso, now, session_status
from .orders import Trading, allocation_view
from .performance import PerformanceHistory
from .research import allocation, current_estimate, simulate_projection, update_signals
from .risk import ASSETS, QUESTIONS, SYMBOLS
from .store import Store, pack, unpack
from .stream import FEEDS, MarketStream
from .valuation import account_returns, withdrawal_assessment

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
basic_auth = HTTPBasic(auto_error=False)


def create_app(database=None, replay=None, broker=None, stream=None):
    data_mode = os.getenv("TAVRENIQ_DATA", "replay")
    mode = os.getenv("TAVRENIQ_BROKER", "local")
    if data_mode not in {"replay", "yahoo"} or mode not in MODES:
        raise RuntimeError("Invalid Tavreniq data or brokerage mode.")
    market = Market(data_mode == "replay" if replay is None else replay)
    chart_market = Market(False) if market.replay else market
    replay_market = market if market.replay else Market(True)
    feed = os.getenv("ALPACA_DATA_FEED", "iex")
    if feed not in FEEDS:
        raise RuntimeError("ALPACA_DATA_FEED must be iex, sip, or delayed_sip.")
    stream = stream or MarketStream(feed, os.getenv("ALPACA_DATA_KEY", ""), os.getenv("ALPACA_DATA_SECRET", ""))
    store = Store(database or os.getenv("TAVRENIQ_DB", str(ROOT / "data/tavreniq.sqlite3")))
    user = os.getenv("TAVRENIQ_USER", "")
    password = os.getenv("TAVRENIQ_PASSWORD", "")
    if bool(user) != bool(password):
        raise RuntimeError("Set both TAVRENIQ_USER and TAVRENIQ_PASSWORD.")
    if broker is None:
        if mode == "local":
            broker = Simulation(store, market)
        else:
            if market.replay:
                raise RuntimeError("Alpaca requires Yahoo mode. Replay is available with local simulation.")
            if not user or len(password) < 16:
                raise RuntimeError("Alpaca requires an authenticated owner with a password of at least 16 characters.")
            if mode == "live" and os.getenv("TAVRENIQ_ENABLE_LIVE") != "true":
                raise RuntimeError("Live requires TAVRENIQ_ENABLE_LIVE=true.")
            prefix = f"ALPACA_{mode.upper()}"
            values = [os.getenv(f"{prefix}_{suffix}", "") for suffix in ("ACCOUNT_ID", "KEY", "SECRET")]
            if not all(values):
                raise RuntimeError(f"Set the {prefix} account ID, key and secret.")
            if mode == "live" and values[1] == os.getenv("ALPACA_PAPER_KEY"):
                raise RuntimeError("Live and Paper credentials must be separate.")
            feed = os.getenv("ALPACA_QUOTE_FEED", "iex")
            if feed not in {"iex", "sip"}:
                raise RuntimeError("ALPACA_QUOTE_FEED must be iex or sip.")
            broker = Alpaca(mode, *values, feed)

    dataset = "replay-2025-11-28" if market.replay else "yahoo"
    scope = hashlib.sha256(f"{user or 'local-owner'}|{broker.mode}|{getattr(broker, 'account_id', broker.account)}|{dataset}".encode()).hexdigest()
    trading = Trading(store, broker, market)
    auto_trader = AutoTrader(store, broker.mode)
    history = PerformanceHistory(store, market, trading)
    notifications = trading.notifications
    viewers = 0
    signal_lock = Lock()
    ticket_key = token_bytes(32)

    def sign_ticket(expiry):
        return hmac.new(ticket_key, f"{scope}/{expiry}".encode(), hashlib.sha256).hexdigest()

    def valid_ticket(value):
        expiry, _, signature = value.partition(".")
        return (expiry.isascii() and expiry.isdecimal() and len(expiry) <= 12 and int(expiry) >= int(now().timestamp())
                and len(signature) == 64 and signature.isascii() and compare_digest(sign_ticket(expiry), signature))

    def authorized(credentials: HTTPBasicCredentials | None = Depends(basic_auth)):
        if user and (credentials is None or
                     not compare_digest(credentials.username.encode(), user.encode()) or
                     not compare_digest(credentials.password.encode(), password.encode())):
            raise HTTPException(401, "Sign in as the Tavreniq account owner.", {"WWW-Authenticate": 'Basic realm="Tavreniq"'})
        return scope

    def mutation(request: Request, owner: str = Depends(authorized)):
        # Browsers must pass a same-origin preflight to set this header. No CORS is enabled.
        if request.headers.get("X-Tavreniq-Action") != "1" or request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise HTTPException(403, "Use the Tavreniq dashboard to perform this action.")
        return owner

    def profile(owner):
        with store.connection() as db:
            record = db.execute("""SELECT p.answers, p.assessment, a.id, a.report FROM profiles p
                                   JOIN allocations a ON a.id = (SELECT MAX(id) FROM allocations WHERE scope=p.scope)
                                   WHERE p.scope=?""", (owner,)).fetchone()
        if not record:
            return None
        answers, assessment = unpack(record["answers"]), unpack(record["assessment"])
        if not isinstance(answers, dict) or not isinstance(assessment, dict) or not {
                "constraints", "category", "capacity", "tolerance", "experience", "stock_cap"}.issubset(assessment):
            return None
        validated = withdrawal_assessment(answers, {"status": "stale"}, assessment.get("withdrawal"))
        if "errors" in validated:
            return None
        return {"answers": answers, "assessment": assessment, "allocation_id": record["id"], "report": unpack(record["report"])}

    def require_profile(owner):
        if profile(owner) is None:
            raise HTTPException(409, "Complete the risk questionnaire to continue.")
        return owner

    def ready_owner(owner=Depends(authorized)):
        return require_profile(owner)

    def ready_mutation(owner=Depends(mutation)):
        return require_profile(owner)

    def directory(owner, db):
        return [dict(row) for row in db.execute(
            "SELECT symbol, name, kind FROM asset_directory WHERE scope=?", (owner,))]

    def selections(owner, kind=None, db=None):
        if db is None:
            with store.connection() as connection:
                return selections(owner, kind, connection)
        rows = db.execute("""SELECT list, symbol, name, kind FROM asset_selections WHERE scope=?
                             AND (? IS NULL OR list=?) ORDER BY symbol""", (owner, kind, kind))
        return [dict(row) for row in rows]

    def known_symbols(owner):
        saved = profile(owner)
        targets = saved["report"]["weights"] if saved else {}
        with store.connection() as db:
            catalog = directory(owner, db) if saved else []
        return {*SYMBOLS, *(asset["symbol"] for asset in [*selections(owner), *catalog]),
                *(s for s in targets if s != "USD"), *trading.holdings.get(owner, set())}

    def signal_symbols():
        saved = profile(scope)
        return tuple(dict.fromkeys((*SYMBOLS, *((s for s in saved["report"]["weights"] if s != "USD") if saved else ()))))

    def signal_records():
        with store.connection() as db:
            return {row["symbol"]: unpack(row["record"]) for row in db.execute(
                """SELECT symbol, record FROM signals s WHERE dataset=? AND generated_at=(
                   SELECT MAX(generated_at) FROM signals WHERE dataset=s.dataset AND symbol=s.symbol)""", (dataset,))}

    def signals(force=False):
        with signal_lock:
            latest = signal_records()
            symbols = signal_symbols()
            clock = market.clock()
            label = completed(clock)
            last_close = iso(CALENDAR.session_close(label))
            eligible_at = CALENDAR.session_close(label) + timedelta(minutes=int(os.getenv("TAVRENIQ_AFTER_CLOSE_MINUTES", "20")))
            if (force or any(symbol not in latest for symbol in symbols)) and (market.replay or clock >= eligible_at):
                missing = [symbol for symbol in symbols if latest.get(symbol, {}).get("data_at") != last_close]
                if missing:
                    updates = update_signals(market, missing)
                    completed_records = [item for item in updates if item["data_at"] == last_close]
                    with store.connection(write=True) as db:
                        db.executemany("INSERT OR REPLACE INTO signals VALUES (?, ?, ?, ?)",
                                       ((s["symbol"], dataset, s["generated_at"], pack(s)) for s in completed_records))
                    latest.update((item["symbol"], item) for item in completed_records)
            response = {}
            for symbol in symbols:
                item = latest.get(symbol, {})
                if item.get("data_at") != last_close:
                    item = {"symbol": symbol, "status": "waiting_daily", "action": "Wait", "threshold": .003,
                            "predicted": None, "generated_at": None, "data_at": item.get("data_at"),
                            "backtest": item.get("backtest"), "ny_date": label.date().isoformat()}
                else:
                    item = {**item, "ny_date": label.date().isoformat()}
                response[symbol] = item
            return response

    def persist_profile(owner, selected, assessment, reason, expected_version=None):
        report = allocation(market, assessment["constraints"])
        previous = profile(owner)
        if previous and previous["report"].get("exit_symbols"):
            report["exit_symbols"] = previous["report"]["exit_symbols"]
        if previous and previous["report"].get("custom_spec"):
            spec = previous["report"]["custom_spec"]
            prior = previous["report"]["weights"]
            report["exit_symbols"] = sorted({*report.get("exit_symbols", []), *(s for s in prior if s != "USD")})
            try:
                analysis = run_analysis(market, assessment, spec["picks"], spec["fixed"],
                                        baseline_weights=report["weights"],
                                        preserve=prior if reason == "questionnaire" else None)
                if analysis["restrictions"]:
                    raise AnalysisError(" ".join(analysis["restrictions"]))
                report = activated_report(report, analysis)
                if reason == "questionnaire":
                    report["target_note"] = "Your active custom weights still meet the updated rules. The comparison shows the new recommendation."
            except AnalysisError as exc:
                report["target_note"] = f"The prior target could not be kept. {exc} The updated recommendation is active."
        report["profile_at_generation"] = {"answers": selected, "assessment": assessment}
        report["target_reason"] = reason
        with store.connection(write=True) as db:
            if expected_version is not None:
                latest = db.execute("SELECT MAX(id) FROM allocations WHERE scope=?", (owner,)).fetchone()[0]
                if latest != expected_version:
                    return None
            db.execute("""INSERT INTO profiles VALUES (?, ?, ?) ON CONFLICT(scope)
                          DO UPDATE SET answers=excluded.answers, assessment=excluded.assessment""",
                       (owner, pack(selected), pack(assessment)))
            if reason == "questionnaire":
                db.execute("DELETE FROM questionnaire_progress WHERE scope=?", (owner,))
            version = db.execute("INSERT INTO allocations(scope,generated_at,report) VALUES (?, ?, ?)",
                                 (owner, report["generated_at"], pack(report))).lastrowid
        return {"assessment": assessment, "allocation_id": version, "answers": selected, "report": report}

    def effective_profile(owner, fx=None):
        saved = profile(owner)
        if not saved:
            return None
        if saved["answers"].get("withdrawal_currency", "USD") != "HKD" or not saved["answers"]["withdrawal"]:
            if "withdrawal" not in saved["assessment"]:
                saved["assessment"] = withdrawal_assessment(saved["answers"], fx or {})
            return saved
        fx = fx if fx is not None else market.fx()
        previous = saved["assessment"].get("withdrawal") or {}
        assessment = withdrawal_assessment(saved["answers"], fx, previous)
        converted = assessment["withdrawal"]
        if converted["status"] == "waiting_fx":
            saved["assessment"] = {**saved["assessment"], "withdrawal": converted}
            return saved
        if converted["usd_required"] != previous.get("usd_required"):
            return (persist_profile(owner, saved["answers"], assessment, "fx_change", saved["allocation_id"])
                    or effective_profile(owner, fx))
        saved["assessment"] = {**saved["assessment"], "withdrawal": converted}
        return saved

    def plan(owner, saved, records, snapshot=None, version=None):
        if not saved:
            return {"draft": None, "status": "no_profile", "breaches": [],
                    "message": "Complete the risk questionnaire to generate a rebalancing draft."}
        return trading.plan(owner, saved["allocation_id"], saved["report"], saved["assessment"], records, snapshot, version)

    def build_projection(report, snapshot):
        if report is None or report.get("mean") is None or report.get("cov") is None:
            return None
        try:
            paths = max(1, int(os.getenv("TAVRENIQ_PROJECTION_PATHS", "1000")))
        except ValueError:
            paths = 1000
        try:
            horizon = max(1, int(os.getenv("TAVRENIQ_PROJECTION_HORIZON", "252")))
        except ValueError:
            horizon = 252
        start = snapshot["value"] if snapshot.get("value") else 100.
        override = os.getenv("TAVRENIQ_PROJECTION_START", "")
        if override:
            try:
                start = float(override)
            except ValueError:
                pass
        return simulate_projection(report["weights"], report["mean"], report["cov"], report.get("risk_assets"),
                                   paths=paths, steps=horizon, start=max(0., start))

    async def schedule():
        interval = int(os.getenv("TAVRENIQ_SIGNAL_POLL_SECONDS", "60"))
        delay = int(os.getenv("TAVRENIQ_AFTER_CLOSE_MINUTES", "20"))
        last_attempt = None
        while True:
            clock = now()
            close = CALENDAR.session_close(completed(clock))
            if clock >= close + timedelta(minutes=delay) and (last_attempt is None or (clock - last_attempt).total_seconds() >= max(60, interval)):
                try:
                    previous = signal_records()
                    if any(previous.get(symbol, {}).get("data_at") != iso(close) for symbol in signal_symbols()):
                        last_attempt = clock
                        await asyncio.to_thread(signals, True)
                except Exception:
                    logging.getLogger(__name__).exception("After-close signal refresh failed")
            await asyncio.sleep(max(15, interval))

    async def auto_trade():
        interval = max(15, auto_trader.limits()["poll_seconds"])
        while True:
            try:
                await asyncio.to_thread(auto_trader.run, scope, market, trading, effective_profile, plan, signals)
            except Exception:
                logging.getLogger(__name__).exception("Auto-trade evaluation failed")
            await asyncio.sleep(interval)

    async def monitor_market():
        queue = stream.register()
        watched = set()
        until = 0.
        cache = {}
        pending = {}
        lock = asyncio.Semaphore(4)

        async def read_close(symbol, day, clock):
            async with lock:
                result = await asyncio.to_thread(stream.history, symbol, clock)
            return (symbol, day), (result.get("previous_close") if result else None, now())

        try:
            while True:
                loop_time = asyncio.get_running_loop().time()
                if loop_time >= until:
                    until = loop_time + 5
                    watched = await asyncio.to_thread(watch_set, scope) if viewers else set()
                    stream.subscribe(queue, watched)
                    if viewers:
                        await asyncio.to_thread(notifications.session_shocks, scope, market.clock(), watched)
                for symbol, task in list(pending.items()):
                    if task.done():
                        del pending[symbol]
                        key, close = task.result()
                        cache[key] = close
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=max(.05, until - loop_time))
                except asyncio.TimeoutError:
                    continue
                if event["type"] != "trade" or event["symbol"] not in watched:
                    continue
                symbol, clock = event["symbol"], market.clock()
                if not is_open(clock):
                    continue
                day = clock.astimezone(ET).date().isoformat()
                if event["ny_date"] != day:
                    continue
                if cache and next(iter(cache))[1] != day:
                    cache.clear()
                key = (symbol, day)
                close, observed = cache.get(key, (None, None))
                if not close and (not observed or (now() - observed).total_seconds() >= 45):
                    if symbol not in pending:
                        pending[symbol] = asyncio.create_task(read_close(symbol, day, clock))
                    continue
                if close:
                    await asyncio.to_thread(notifications.observe_shock, scope, event, close, stream.feed, clock,
                                            symbol in trading.holdings.get(scope, set()))
        finally:
            stream.unregister(queue)
            for task in pending.values():
                task.cancel()
            await asyncio.gather(*pending.values(), return_exceptions=True)

    def watch_set(owner):
        rows = selections(owner)
        hidden = {row["symbol"] for row in rows if row["list"] == "watchlist_hidden"}
        extra = {row["symbol"] for row in rows if row["list"] == "watchlist"}
        return (set(DEFAULTS) - hidden) | extra | trading.holdings.get(owner, set())

    background_tasks: list[asyncio.Task] = []

    def start_background():
        if background_tasks:
            return
        if not market.replay and os.getenv("TAVRENIQ_AUTO_SIGNALS", "true") == "true":
            background_tasks.append(asyncio.create_task(schedule()))
        if not market.replay and stream.enabled and stream.feed in {"iex", "sip"}:
            background_tasks.append(asyncio.create_task(monitor_market()))
        if auto_trader.deployment_enabled():
            background_tasks.append(asyncio.create_task(auto_trade()))

    async def stop_background():
        nonlocal background_tasks
        tasks, background_tasks = background_tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @asynccontextmanager
    async def lifespan(_app):
        start_background()
        try:
            yield
        finally:
            await stop_background()
        await stream.close()
        for adapter in {market, chart_market, replay_market}:
            adapter.pool.shutdown(wait=False, cancel_futures=True)

    api = FastAPI(title="Tavreniq", lifespan=lifespan)
    api.state.market, api.state.store, api.state.trading = market, store, trading
    api.state.auto_trader = auto_trader
    api.state.chart_market = chart_market
    api.state.stream = stream
    api.state.notifications = notifications
    api.state.refresh_signals = lambda: signals(True)

    async def apply_data_mode(replay: bool):
        nonlocal market, chart_market, replay_market, dataset, scope, broker, trading, history, notifications
        await stop_background()
        for adapter in {market, chart_market, replay_market}:
            adapter.pool.shutdown(wait=False, cancel_futures=True)
        market = Market(replay)
        chart_market = Market(False) if market.replay else market
        replay_market = market if market.replay else Market(True)
        dataset = "replay-2025-11-28" if market.replay else "yahoo"
        broker = Simulation(store, market)
        scope = hashlib.sha256(
            f"{user or 'local-owner'}|{broker.mode}|{getattr(broker, 'account_id', broker.account)}|{dataset}".encode()).hexdigest()
        trading = Trading(store, broker, market)
        history = PerformanceHistory(store, market, trading)
        notifications = trading.notifications
        api.state.market, api.state.trading = market, trading
        api.state.chart_market = chart_market
        api.state.notifications = notifications
        api.state.refresh_signals = lambda: signals(True)
        start_background()

    @api.get("/api/health")
    def health():
        return {"status": "ok"}

    @api.get("/api/config")
    def config(_owner=Depends(authorized)):
        return {"mode": broker.mode, "mode_label": MODES[broker.mode], "replay": market.replay,
                "symbols": SYMBOLS, "market_time": iso(market.clock()), "account": broker.account,
                "session": session_status(market.clock()), "submission_open": is_open(market.execution_clock()),
                "stream_auth": bool(user), "onboarding_complete": profile(_owner) is not None}

    @api.post("/api/data-mode")
    async def switch_data_mode(body: dict[str, Any], _owner=Depends(mutation)):
        requested = body.get("replay")
        if type(requested) is not bool:
            raise HTTPException(422, "Choose Replay or Yahoo market data.")
        if broker.mode != "local":
            raise HTTPException(409, "Data mode switching is available in local simulation. Alpaca requires Yahoo data.")
        if requested != market.replay:
            await apply_data_mode(requested)
        return {"mode": broker.mode, "mode_label": MODES[broker.mode], "replay": market.replay,
                "symbols": SYMBOLS, "market_time": iso(market.clock()), "account": broker.account,
                "session": session_status(market.clock()), "submission_open": is_open(market.execution_clock()),
                "stream_auth": bool(user), "onboarding_complete": profile(_owner) is not None}

    @api.get("/api/questionnaire")
    def questions(owner=Depends(authorized)):
        saved = profile(owner)
        with store.connection() as db:
            draft = db.execute("SELECT answers, step FROM questionnaire_progress WHERE scope=?", (owner,)).fetchone()
        return {"questions": [{"id": key, "prompt": prompt, "options": options} for key, prompt, options in QUESTIONS],
                "answers": unpack(draft["answers"]) if draft else saved["answers"] if saved else {},
                "step": draft["step"] if draft else 0,
                "assessment": saved["assessment"] if saved else None}

    @api.post("/api/questionnaire/progress")
    def save_progress(body: dict[str, Any], owner=Depends(mutation)):
        answers, step = body.get("answers"), body.get("step")
        if (not isinstance(answers, dict) or type(step) is not int or not 0 <= step < len(QUESTIONS)
                or len(answers) > len(QUESTIONS) + 1):
            raise HTTPException(422, "Questionnaire progress is invalid.")
        keys = {key for key, _, _ in QUESTIONS} | {"withdrawal_currency"}
        data = {key: value for key, value in answers.items() if key in keys and
                (type(value) in (int, float) and 0 <= value <= 1e9 or isinstance(value, str) and len(value) <= 64)}
        with store.connection(write=True) as db:
            db.execute("""INSERT INTO questionnaire_progress VALUES (?, ?, ?) ON CONFLICT(scope)
                          DO UPDATE SET answers=excluded.answers, step=excluded.step""", (owner, pack(data), step))
        return {"saved": True}

    @api.post("/api/questionnaire")
    def questionnaire(answers: dict[str, Any], owner=Depends(mutation)):
        currency = answers.get("withdrawal_currency", "USD")
        fx = market.fx() if currency == "HKD" else {}
        assessment = withdrawal_assessment(answers, fx)
        if "errors" in assessment:
            return JSONResponse(assessment, status_code=422)
        selected = {**{key: answers[key] for key, _, _ in QUESTIONS}, "withdrawal_currency": currency}
        saved = persist_profile(owner, selected, assessment, "questionnaire")
        return {"assessment": assessment, "allocation_id": saved["allocation_id"]}

    @api.get("/api/assets")
    def assets(owner=Depends(ready_owner)):
        rows = selections(owner)
        hidden = {row["symbol"] for row in rows if row["list"] == "watchlist_hidden"}
        watchlist = [asset_result(symbol, *info) for symbol, info in DEFAULTS.items() if symbol not in hidden]
        watchlist.extend(row for row in rows if row["list"] == "watchlist" and row["symbol"] not in DEFAULTS)
        return {"watchlist": watchlist, "analysis": [row for row in rows if row["list"] == "analysis"]}

    @api.get("/api/assets/search")
    def asset_search(q: str, owner=Depends(ready_owner)):
        rows = search(q, replay=market.replay)
        with store.connection(write=True) as db:
            db.executemany("""INSERT INTO asset_directory VALUES (?, ?, ?, ?, ?) ON CONFLICT(scope, symbol)
                              DO UPDATE SET name=excluded.name, kind=excluded.kind, observed_at=excluded.observed_at""",
                           ((owner, row["symbol"], row["name"], row["kind"], iso(now())) for row in rows))
            db.execute("""DELETE FROM asset_directory WHERE scope=? AND symbol NOT IN
                         (SELECT symbol FROM asset_directory WHERE scope=? ORDER BY observed_at DESC LIMIT 100)""", (owner, owner))
        return rows

    @api.post("/api/assets/{kind}")
    def select_asset(kind: str, body: dict[str, Any], owner=Depends(ready_mutation)):
        symbol = canonical(body.get("symbol", "")) if isinstance(body.get("symbol"), str) else None
        selected = body.get("selected")
        if kind not in {"watchlist", "analysis"} or not symbol or type(selected) is not bool:
            raise HTTPException(422, "Choose a valid U.S. symbol and selection action.")
        if kind == "watchlist" and symbol in DEFAULTS:
            with store.connection(write=True) as db:
                if selected:
                    db.execute("DELETE FROM asset_selections WHERE scope=? AND list='watchlist_hidden' AND symbol=?", (owner, symbol))
                else:
                    db.execute("INSERT OR IGNORE INTO asset_selections VALUES (?, 'watchlist_hidden', ?, ?, ?)",
                               (owner, symbol, *DEFAULTS[symbol]))
            return assets(owner)
        if not selected:
            with store.connection(write=True) as db:
                db.execute("DELETE FROM asset_selections WHERE scope=? AND list=? AND symbol=?", (owner, kind, symbol))
            return assets(owner)
        if kind == "analysis" and symbol in ASSETS:
            raise HTTPException(422, "This symbol is already in the recommended universe.")
        with store.connection() as db:
            known = [*selections(owner, db=db), *directory(owner, db)]
        existing = next((row for row in known if row["symbol"] == symbol), None)
        asset = existing or next((row for row in search(symbol, replay=market.replay) if row["symbol"] == symbol), None)
        if asset is None:
            raise HTTPException(422, "The symbol could not be validated as a supported U.S. stock or ETF.")
        with store.connection(write=True) as db:
            current = selections(owner, kind, db)
            if len(current) >= LIMIT and not any(row["symbol"] == symbol for row in current):
                raise HTTPException(422, f"Select up to {LIMIT} assets in each list.")
            db.execute("INSERT OR IGNORE INTO asset_selections VALUES (?, ?, ?, ?, ?)",
                       (owner, kind, symbol, asset["name"], asset["kind"]))
        return assets(owner)

    @api.post("/api/allocation/analyze")
    def analyze(body: dict[str, Any], owner=Depends(ready_mutation)):
        saved = effective_profile(owner)
        if not saved:
            raise HTTPException(409, "Complete the risk questionnaire before calculating an analysis.")
        picks = selections(owner, "analysis")
        mode = body.get("mode")
        fixed = None
        if mode == "fixed":
            symbol = canonical(body.get("symbol", "")) if isinstance(body.get("symbol"), str) else None
            weight = body.get("weight")
            if symbol not in {asset["symbol"] for asset in picks} or type(weight) not in (int, float) or not 0 <= weight <= 1:
                raise HTTPException(422, "Choose a selected candidate and a weight between 0% and 100%.")
            fixed = (symbol, weight)
        elif mode != "optimize":
            raise HTTPException(422, "Choose an analysis mode.")
        try:
            result = run_analysis(market, saved["assessment"], picks, fixed, baseline_weights=saved["report"]["weights"])
        except AnalysisError as exc:
            raise HTTPException(422, str(exc)) from exc
        with store.connection(write=True) as db:
            identifier = db.execute("INSERT INTO allocation_analyses(scope, allocation_id, selections, details) VALUES (?, ?, ?, ?)",
                                    (owner, saved["allocation_id"], pack(picks), pack(result))).lastrowid
        return {"id": identifier, **public_analysis(result)}

    @api.post("/api/allocation/analyses/{identifier}/activate")
    def activate(identifier: int, owner=Depends(ready_mutation)):
        saved = effective_profile(owner)
        if not saved or (saved["assessment"].get("withdrawal") or {}).get("status") == "waiting_fx":
            raise HTTPException(409, "A current risk assessment and verified cash floor are required.")
        with store.connection(write=True) as db:
            row = db.execute("SELECT * FROM allocation_analyses WHERE scope=? AND id=?", (owner, identifier)).fetchone()
            latest = db.execute("SELECT MAX(id) FROM allocations WHERE scope=?", (owner,)).fetchone()[0]
            if not row:
                raise HTTPException(404, "Analysis not found.")
            if (latest != row["allocation_id"] or latest != saved["allocation_id"] or
                    selections(owner, "analysis", db) != unpack(row["selections"])):
                raise HTTPException(409, "Your target or candidates changed. Recalculate before activating.")
            analysis = unpack(row["details"])
            problems = activation_issues(analysis, saved["assessment"])
            if problems:
                raise HTTPException(422, " ".join(problems))
            if analysis["period"][-1] != iso(CALENDAR.session_close(completed(market.clock()))):
                raise HTTPException(409, "A new session completed. Recalculate before activating.")
            report = activated_report(saved["report"], analysis)
            version = db.execute("INSERT INTO allocations(scope, generated_at, report) VALUES (?, ?, ?)",
                                 (owner, report["generated_at"], pack(report))).lastrowid
        return {"allocation_id": version}

    @api.get("/api/market/stream-ticket")
    def stream_ticket(_owner=Depends(authorized)):
        expiry = str(int(now().timestamp()) + 60)
        return JSONResponse({"ticket": f"{expiry}.{sign_ticket(expiry)}"}, headers={"Cache-Control": "no-store"})

    @api.websocket("/api/market/stream")
    async def market_socket(socket: WebSocket):
        origin = socket.headers.get("origin")
        if origin and urlsplit(origin).netloc != socket.headers.get("host"):
            await socket.close(code=1008)
            return
        credentials = None
        header = socket.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                value = base64.b64decode(header[6:], validate=True).decode()
                username, separator, supplied = value.partition(":")
                if separator:
                    credentials = HTTPBasicCredentials(username=username, password=supplied)
            except (ValueError, binascii.Error):
                pass
        protocols = socket.scope.get("subprotocols", [])
        ticket = next((item[7:] for item in protocols if item.startswith("ticket.")), "")
        if user and valid_ticket(ticket):
            owner = scope
        else:
            try:
                owner = authorized(credentials)
            except HTTPException:
                await socket.close(code=1008)
                return
        await socket.accept(subprotocol="tavreniq" if "tavreniq" in protocols else None)
        queue = stream.register()

        async def receive():
            allowed = await asyncio.to_thread(known_symbols, owner)
            while True:
                payload = await socket.receive_json()
                symbols = payload.get("symbols") if isinstance(payload, dict) else None
                if isinstance(symbols, list) and any(isinstance(symbol, str) and symbol not in allowed for symbol in symbols):
                    allowed = await asyncio.to_thread(known_symbols, owner)
                if (not isinstance(symbols, list) or len(symbols) > len(DEFAULTS) + LIMIT * 2 or
                        not all(isinstance(symbol, str) and symbol in allowed for symbol in symbols)):
                    await socket.close(code=1008)
                    return
                stream.subscribe(queue, symbols)

        async def relay():
            while True:
                await socket.send_json(await queue.get())

        tasks = [asyncio.create_task(receive()), asyncio.create_task(relay())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            stream.unregister(queue)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    @api.get("/api/market/fx")
    def fx_rate(_owner=Depends(authorized)):
        return market.fx()

    @api.get("/api/market/bars")
    def bars(symbol: str, range: str = "1d", interval: str = "1m", source: str = "default", owner=Depends(authorized)):
        if (range, interval) not in PAIRS or source not in {"default", "market", "replay"} or symbol not in known_symbols(owner):
            raise HTTPException(422, "Use a supported symbol and either 1d/1m or 1mo/1d.")
        if source == "market":
            if interval == "1m":
                history = stream.history(symbol, chart_market.clock())
                if history is not None:
                    return history
                return {**chart_market.bars(symbol, range, interval), "fallback": True}
            return chart_market.bars(symbol, range, interval)
        return (replay_market if source == "replay" else market).bars(symbol, range, interval)

    @api.get("/api/portfolio")
    def portfolio(owner=Depends(ready_owner)):
        fx = market.fx()
        saved = effective_profile(owner, fx)
        version = trading.version(owner)
        snapshot = trading.snapshot(owner)
        review = plan(owner, saved, signals() if saved else {}, snapshot, version)
        performance = account_returns(snapshot, trading.broker, market, fx)
        history.observe_local(owner, snapshot)
        projection = build_projection(saved["report"] if saved else None, snapshot)
        return {**snapshot, "allocation": review.get("allocation", allocation_view(snapshot)),
                "assessment": saved["assessment"] if saved else None, "draft": review["draft"],
                "breaches": review["breaches"], "review": review, "fx": fx, "performance": performance,
                "fallback": saved["report"]["fallback"] if saved else None,
                "target_note": saved["report"].get("target_note") if saved else None,
                "projection": projection}

    @api.get("/api/allocation")
    def report(owner=Depends(ready_owner)):
        saved = effective_profile(owner)
        if not saved:
            raise HTTPException(404, "Complete the risk questionnaire to generate an allocation.")
        result = saved["report"].copy()
        snapshot = trading.snapshot(owner)
        waiting = (saved["assessment"].get("withdrawal") or {}).get("status") == "waiting_fx"
        draft = trading.current_draft(owner, saved["allocation_id"]) if not waiting else None
        rows = allocation_view(snapshot, result, draft)
        current = current_estimate(market, result, rows)
        result["backtest"] = convert_allocation_history(result["backtest"], market.fx_history())
        projection = build_projection(result, snapshot)
        return {"assessment": saved["assessment"], "allocation_id": saved["allocation_id"], "allocation": rows,
                **{key: value for key, value in result.items() if key not in {"mean", "cov", "profile_at_generation", "custom_spec"}},
                "current": current, "projection": projection}

    @api.get("/api/rebalance/backtest")
    def rebalancing_backtest(owner=Depends(ready_owner)):
        saved = effective_profile(owner)
        if not saved:
            return {"comparison": None}
        return compare(market, saved["assessment"], saved["answers"]) or {"comparison": None}

    @api.get("/api/signals")
    def list_signals(_owner=Depends(authorized)):
        return list(signals().values())

    @api.post("/api/signals/refresh")
    def refresh_signals(owner=Depends(ready_mutation)):
        records = signals(True)
        return {"signals": list(records.values()), "rebalance": plan(owner, effective_profile(owner), records)}

    @api.get("/api/backtests")
    def backtests(_owner=Depends(authorized)):
        return {key: item["backtest"] for key, item in signals().items()}

    @api.get("/api/drafts")
    def drafts(owner=Depends(ready_owner)):
        return plan(owner, effective_profile(owner), signals())

    @api.post("/api/drafts")
    def generate(owner=Depends(ready_mutation)):
        return plan(owner, effective_profile(owner), signals())

    @api.post("/api/drafts/{draft_id}/approve")
    def approve(draft_id: str, owner=Depends(ready_mutation)):
        saved = effective_profile(owner)
        if not saved:
            raise HTTPException(409, "Complete the risk questionnaire before approving an order.")
        return trading.approve(owner, draft_id, saved["assessment"])

    @api.get("/api/auto-trade")
    def auto_trade_state(owner=Depends(ready_owner)):
        return auto_trader.state(owner, market)

    @api.post("/api/auto-trade")
    def auto_trade_configure(body: dict[str, Any], owner=Depends(ready_mutation)):
        auto_trader.configure(owner, body)
        return auto_trader.state(owner, market)

    @api.post("/api/auto-trade/halt")
    def auto_trade_halt(body: dict[str, Any] | None = None, owner=Depends(ready_mutation)):
        auto_trader.halt(owner, (body or {}).get("reason"))
        return auto_trader.state(owner, market)

    @api.post("/api/auto-trade/resume")
    def auto_trade_resume(owner=Depends(ready_mutation)):
        auto_trader.resume(owner)
        return auto_trader.state(owner, market)

    @api.post("/api/auto-trade/run")
    def auto_trade_run(owner=Depends(ready_mutation)):
        result = auto_trader.run(owner, market, trading, effective_profile, plan, signals)
        return {"result": result, "state": auto_trader.state(owner, market)}

    @api.get("/api/orders")
    def orders(owner=Depends(ready_owner)):
        return trading.orders(owner)

    @api.get("/api/portfolio/returns")
    def daily_returns(month: str | None = None, owner=Depends(ready_owner)):
        try:
            chosen = date.fromisoformat(month + "-01") if month else market.clock().astimezone(ET).date()
            if chosen.year < CALENDAR.first_session.year + 1 or chosen.year >= CALENDAR.last_session.year:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(422, "Choose an available calendar month in YYYY-MM format.") from exc
        return history.month(owner, chosen.year, chosen.month)

    @api.get("/api/portfolio/goal")
    def goal(owner=Depends(ready_owner)):
        with store.connection() as db:
            record = db.execute("SELECT amount, currency, target_date FROM portfolio_goals WHERE scope=?", (owner,)).fetchone()
        return {"goal": dict(record) if record else None, "cumulative": history.cumulative(owner)}

    @api.post("/api/portfolio/goal")
    def save_goal(body: dict[str, Any], owner=Depends(ready_mutation)):
        amount, currency, target = body.get("amount"), body.get("currency"), body.get("target_date")
        try:
            valid_date = isinstance(target, str) and date.fromisoformat(target).isoformat() == target
        except ValueError:
            valid_date = False
        if type(amount) not in (int, float) or not 0 < amount <= 1e12 or currency not in ("USD", "HKD") or not valid_date:
            raise HTTPException(422, "Enter a positive goal amount, USD or HKD, and a target date.")
        with store.connection(write=True) as db:
            db.execute("""INSERT INTO portfolio_goals VALUES (?, ?, ?, ?) ON CONFLICT(scope)
                          DO UPDATE SET amount=excluded.amount, currency=excluded.currency, target_date=excluded.target_date""",
                       (owner, amount, currency, target))
        return {"amount": amount, "currency": currency, "target_date": target}

    @api.get("/api/notifications")
    def inbox(before: int | None = None, owner=Depends(ready_owner)):
        if not market.replay:
            notifications.session_shocks(owner, market.clock())
        return notifications.listing(owner, before)

    @api.get("/api/notifications/stream")
    async def notification_stream(request: Request, owner=Depends(ready_owner)):
        async def events():
            nonlocal viewers
            viewers += 1
            previous = None
            tick = 0
            try:
                while not await request.is_disconnected():
                    revision = await asyncio.to_thread(notifications.revision, owner)
                    if revision != previous or tick % 15 == 0:
                        yield f"event: inbox\ndata: {pack(revision)}\n\n"
                        previous = revision
                    tick += 1
                    await asyncio.sleep(1)
            finally:
                viewers -= 1
        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @api.post("/api/notifications/{identifier}/read")
    def read_alert(identifier: int, owner=Depends(ready_mutation)):
        if not notifications.read(owner, identifier):
            raise HTTPException(404, "Notification not found.")
        return {"acknowledged": True}

    @api.get("/api/notifications/{identifier}/review")
    def review_alert(identifier: int, owner=Depends(ready_owner)):
        row = notifications.get(owner, identifier)
        if row is None:
            raise HTTPException(404, "Notification not found.")
        payload = row["payload"]
        kind = row["event_type"]
        if kind.startswith("order_"):
            order = trading.stored_order(owner, payload["client_order_id"])
            if not order:
                return {"resource": "order", "state": "unavailable"}
            return {"resource": "order", "order": trading.reconcile(owner, order)}
        if kind.startswith("shock_"):
            symbol = payload["symbol"]
            if symbol not in known_symbols(owner):
                return {"resource": "market", "state": "unavailable"}
            with store.connection() as db:
                asset = next((item for item in [*directory(owner, db), *selections(owner, db=db)]
                              if item["symbol"] == symbol), None)
            if not market.replay:
                notifications.session_shocks(owner, market.clock())
            state, observation = notifications.shock_state(owner, row)
            return {"resource": "market", "state": state,
                    "asset": asset or asset_result(symbol, *DEFAULTS.get(symbol, (symbol, "stock"))),
                    "observation": observation}
        data = portfolio(owner)
        latest = data["draft"]["id"] if data["draft"] else None
        return {"resource": "plan", "state": notifications.draft_state(owner, payload.get("draft_id"), latest),
                "portfolio": data}

    @api.get("/api/fill-notifications")
    def fill_notifications(owner=Depends(ready_owner)):
        items = trading.fill_notifications(owner)
        with store.connection() as db:
            names = {symbol: fields[0] for symbol, fields in DEFAULTS.items()}
            names.update((item["symbol"], item["name"]) for item in [*directory(owner, db), *selections(owner, db=db)])
        return [{**item, "company_name": names.get(item["symbol"], item["symbol"])} for item in items]

    @api.post("/api/fill-notifications/{broker_order_id}/read")
    def acknowledge_fill(broker_order_id: str, owner=Depends(ready_mutation)):
        trading.acknowledge_fill(owner, broker_order_id)
        return {"acknowledged": True}

    front = ROOT / "dist"
    if (front / "assets").is_dir():
        api.mount("/assets", StaticFiles(directory=front / "assets"), name="assets")

    @api.get("/", include_in_schema=False)
    def index(_owner=Depends(authorized)):
        path = front / "index.html"
        if not path.is_file():
            raise HTTPException(503, "Build the dashboard with npm run build or use the Vite development server.")
        return FileResponse(path)

    @api.get("/favicon.svg", include_in_schema=False)
    def favicon():
        return FileResponse(ROOT / "public/favicon.svg")

    return api
