# Tavreniq

Tavreniq is the COM3115 Track 2 portfolio allocation and trade timing MVP. The dashboard takes an investor from a 12-question risk profile through a constrained ETF allocation, market and model research, and whole-share limit orders that require individual approval, with an opt-in automated mode. The default account is a local Paper simulation.

## Start locally

Use Node.js 22.12 or newer and Python 3.10 or newer.

```sh
npm ci
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
npm run build
npm start
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The launcher uses `.venv/bin/python` when available. Set `TAVRENIQ_PYTHON` to override it.

For frontend development, run `.venv/bin/python -m backend serve` and `npm run dev` in separate terminals. Vite serves [http://127.0.0.1:5173](http://127.0.0.1:5173) and proxies `/api` to FastAPI. The API schema is available at `/docs` on the FastAPI port.

## Replay without credentials

The default dataset is deterministic synthetic history ending Friday, November 28, 2025. The NYSE closed at 1 p.m. in New York, which is 2 a.m. HKT the next day. The SPY one-minute chart contains 210 bars and carries **REPLAY** and **SIMULATED** labels.

1. A new profile opens the risk questionnaire. Choose **Load Replay example**, continue through the questions, and calculate the allocation. The workspace shows your assessment before the dashboard. The example reserves USD 5,000 from USD 50,000 for near-term withdrawals and produces a Balanced allocation with a 10% cash floor.
2. For an HKD goal, choose **HKD** on the withdrawal question and enter 39,000. In **Allocation report**, compare USD and HKD performance and the three rebalancing rules on common held-out sessions.
3. Return to **Dashboard** and switch the display currency. The equity display changes while target percentages and the USD limit and quantity remain fixed. **Review rebalance** opens the smallest available whole-share adjustment.
4. Inspect the trigger, quote, USD amount, projected weights, and expiry. Click **Approve & Submit**. Replay uses an execution clock 30 seconds before the historical close. The simulated order can fill on the next eligible status poll, at least two seconds after approval. Check **Orders**, **Fills**, **Positions**, and cash.

To repeat from the initial positions, set `TAVRENIQ_DB` to a new SQLite file and restart. Replay begins with USD 50,000 of prior-close equity, including eight SPY and 60 BND shares. Simulation fills an eligible limit at the reference price and models neither an order book nor settlement. The order log stores wall-clock times. The chart and forecast window retain their fixed historical session times.

## Environment

Copy `.env.example` for the available options. Credentials are read by FastAPI from the environment or root `.env`. Keep the API and frontend on the same origin outside Vite development.

| Variable | Use |
| --- | --- |
| `TAVRENIQ_DATA` | `replay` by default. Set `yahoo` for real historical data, the current exchange calendar, and the Market chart by default. |
| `ALPACA_DATA_KEY`, `ALPACA_DATA_SECRET` | Server-side Alpaca data credentials for Market Overview. The chart feed is independent of brokerage mode and does not grant order permission. |
| `ALPACA_DATA_FEED` | `iex` by default. Use `sip` or `delayed_sip` if entitled. |
| `TAVRENIQ_BROKER` | `local` by default. Use `paper` or `live` for Alpaca. Alpaca requires Yahoo data mode. |
| `TAVRENIQ_DB` | SQLite path, default `data/tavreniq.sqlite3`. Replay, Yahoo simulation, and brokerage account scopes keep separate profiles and order records. |
| `TAVRENIQ_USER`, `TAVRENIQ_PASSWORD` | Single account owner via HTTP Basic. Both are required for Alpaca, with a password of at least 16 characters. Use HTTPS when serving outside loopback. |
| `ALPACA_PAPER_ACCOUNT_ID`, `ALPACA_PAPER_KEY`, `ALPACA_PAPER_SECRET` | Authorized Alpaca Paper account and Paper credentials. |
| `TAVRENIQ_ENABLE_LIVE` | Set `true` explicitly for Live. |
| `ALPACA_LIVE_ACCOUNT_ID`, `ALPACA_LIVE_KEY`, `ALPACA_LIVE_SECRET` | Separate, eligible Alpaca Live account and Live credentials. |
| `ALPACA_QUOTE_FEED` | `iex` by default. Use `sip` if the account is entitled to it. |
| `TAVRENIQ_AUTO_SIGNALS`, `TAVRENIQ_AFTER_CLOSE_MINUTES`, `TAVRENIQ_SIGNAL_POLL_SECONDS` | Defaults are `true`, 20 minutes after close, and a 60-second schedule poll. The job waits for the completed daily bar and generates one result per symbol and session. |
| `TAVRENIQ_AUTO_TRADE`, `TAVRENIQ_AUTO_TRADE_LIVE` | Both default `false`. The first is the deployment switch for opt-in automated submission; the second additionally allows it in Alpaca Live. |
| `TAVRENIQ_AUTO_TRADE_DRY_RUN` | Initial dry-run state for a new account. Default `true`; the owner can change it in Settings. |
| `TAVRENIQ_AUTO_TRADE_MAX_NOTIONAL`, `TAVRENIQ_AUTO_TRADE_DAILY_NOTIONAL`, `TAVRENIQ_AUTO_TRADE_MAX_ORDERS_PER_DAY` | Defaults USD 25,000 per order, USD 50,000 per New York session, and three submitted orders per session. |
| `TAVRENIQ_AUTO_TRADE_SYMBOLS`, `TAVRENIQ_AUTO_TRADE_TRIGGERS` | Optional comma-separated symbol allowlist (empty means all eligible symbols) and triggers; defaults include hard limits, available cash, tolerance drift and zero-target exits. |
| `TAVRENIQ_AUTO_TRADE_ALLOW_WAITING_SIGNAL` | Default `false`. When `true`, automated submission also accepts routine drafts that are still waiting for a Ridge signal. |
| `TAVRENIQ_AUTO_TRADE_POLL_SECONDS` | Automated evaluation interval during the regular session. Default `60`, minimum `15`. |
| `TAVRENIQ_DRIFT_ABSOLUTE`, `TAVRENIQ_DRIFT_RELATIVE` | Default fractions `0.05` and `0.25`. The smaller of the absolute amount and the relative fraction of an asset's target sets its band. |
| `TAVRENIQ_FX_MAX_AGE_SECONDS` | Maximum market age of the latest completed USD/HKD bar for reserve decisions. The default is `21600` (six hours). |
| `TAVRENIQ_PROJECTION_PATHS` | Number of Monte Carlo paths for the forward projection fan and return distribution. The default is `1000`. |
| `TAVRENIQ_PROJECTION_HORIZON` | Projection horizon in trading sessions. The default is `252` (one year). |
| `TAVRENIQ_PROJECTION_START` | Optional fixed starting value for the projection. When unset, the projection starts from the account's current equity. |

The unauthenticated local simulation is a single-user workspace for loopback. In Alpaca modes the backend checks account ownership against the configured account ID on brokerage access and verifies the account is active before drafting or submitting. Approval in every mode requires a regular exchange session and a refreshed quote. Alpaca uses a bid or ask at most 90 seconds old. After-hours previews may use the last available regular-session price and must be rechecked before submission. Authorization applies server-side in both modes. Alpaca returns account equity, cash, position marks and cumulative order fills. The dashboard shows the average execution price for partial and completed fills.

A draft expires after 10 minutes. Repeated evaluations reuse it when its executable terms and material constraints are unchanged. The server rechecks the target version, trigger, quantity, brokerage account, open orders, funds, sellable shares, quote, and regular session. One outstanding order at a time prevents overlapping adjustments. Sales fund a dependent purchase only when the broker confirms the fill and reports updated buying power. Each approval creates a durable client order ID and claims one submission attempt. On a disconnect or timeout, Tavreniq looks up that ID. A pending reconciliation blocks later submissions until the brokerage resolves it. Never place a second brokerage order to replace an unresolved submission without establishing the original outcome in the account.

## Market data and models

- SPY, VXUS, BND, AAPL, MSFT, and NVDA are the initial watchlist. The NYSE calendar handles weekends, holidays, early closes, and daylight saving time. The API returns UTC timestamps. The interface displays Hong Kong time and identifies the New York session date. The full New York session stays together across Hong Kong midnight. A normal session is 21:30–04:00 HKT during U.S. daylight saving and 22:30–05:00 HKT during standard time, with the close on the next Hong Kong date. Chart status separates exchange hours from bar freshness. Ridge shows **Waiting for daily data** until Yahoo delivers the latest completed session.
- **Market Overview** defaults to **Market** in Yahoo mode and **Replay** in demo mode. **Replay** remains an explicit chart control in either mode and carries the REPLAY and SIMULATED labels. Changing this chart control does not change the account, target, or order workflow.
- Current Market prices and 1D minute bars use Alpaca's WebSocket feed and same-feed raw REST backfill. IEX is IEX exchange coverage. SIP is consolidated coverage. The delayed SIP option shows **Delayed**. A live badge requires a confirmed upstream subscription and a recent in-session data timestamp. Before connection, during failure, and outside regular hours, the chart shows the applicable reconnecting, unavailable, stale, or closed state. Yahoo intraday history is an explicitly labeled fallback. Alpaca minute bars and Yahoo minute bars never share a series or volume aggregate.
- Trades update the watchlist and selected quote. The selected quote uses the previous regular session's final same-feed minute close when available. Yahoo's unadjusted daily close supplies the fallback reference and watchlist comparison. Alpaca corrected bars replace the previous candle at the same timestamp. Reconnects resubscribe and refresh history. Browsers leave the shared subscription when they leave the page or switch to Replay.
- Completed 1M candles, Markowitz, and Ridge use Yahoo daily history. Daily prices are adjusted by Yahoo's adjusted-to-raw closing price ratio. Only the unfinished daily candle can be appended from compatible Alpaca minute history, with its source labeled separately. Its volume reflects the selected feed. Stock candles have no effect on order authorization or Ridge's completed-session schedule.
- Allocation uses up to 252 aligned daily returns with a minimum of 120. Mean returns and covariance use arithmetic daily estimates annualized over 252 sessions. USD has a modeled zero return, volatility, and covariance. SciPy SLSQP maximizes annual return less three times annual variance subject to long-only weights summing to 100%, equity and individual-asset ceilings, a cash floor, and a volatility budget. The default universe is SPY, VXUS, BND, and USD. Custom candidates use the controls below.
- The allocation backtest updates targets monthly using data through two sessions before the first return earned. The benchmark holds fixed weights of 45% SPY, 20% VXUS, 30% BND, and 5% USD, reset daily. The allocation comparison excludes taxes, costs, and whole-share execution. The application uses unrounded target weights for USD amounts and whole shares for orders. Unspent funds stay in cash.
- Ridge predicts the return from the next trading session’s open to the third session’s close. It uses 1-, 5-, and 20-session returns, distance from the 20-day moving average, 20-session volatility, and relative volume. Chronological 60/20/20 splits purge labels crossing boundaries. The scaler fits on training data, validation selects alpha, and the fixed ±0.30% trigger is evaluated on the held-out set. Baselines include zero forecast, Always Up and Buy and Hold. The long-only strategy skips overlapping trades and uses 5 basis points each for cost and slippage per side.
- Rebalancing distinguishes the Markowitz target, current weights, and projected weights after remaining open orders. Hard exposure and cash limits come first. A review proposes the smallest feasible single whole-share adjustment or shows the remaining breach after an improving leg. Routine reviews use the tolerance band, exit sellable whole shares of zero-target holdings, and prioritize available cash over avoidable sales. Ridge labels routine drafts **Ready for review** or **Waiting for signal**. An owner can review and approve either in session. A 100% USD fallback is labeled when the allocation data or optimizer cannot support a target.
- The rebalancing comparison starts each policy with the same questionnaire funds and uses whole shares at the next regular open, with 5 basis points each for fees and slippage per side. Monthly scheduled reviews, tolerance reviews, and tolerance with Ridge timing share hard limits and held-out sessions. Hard-limit adjustments can occur daily for all policies. The backtests use modeled fills and zero external cash flows. Turnover divides traded notional by starting equity, drift uses half the sum of absolute weight differences, and outside-limit counts use closing weights.
- USD is the account, transaction, and allocation currency. Yahoo Finance `HKD=X` provides estimated **HKD per USD**. Displayed HKD value is USD multiplied by the rate. A fixed HKD withdrawal divides by the rate to obtain the exact USD reserve. The target uses that reserve relative to questionnaire funds, while order sizing enforces the greater of the fixed USD withdrawal and the category's minimum cash share of current equity. A fresh change versions the target. Stale rates stay visible with their timestamp and block reserve-dependent drafts.
- Historical conversions use the last FX bar available at each valuation. Daily FX observations become eligible at the end of the provider's local FX day. The live estimate uses completed five-minute bars. Historical lookups accept a rate up to four calendar days old. Backtests retain sessions with unavailable FX and skip reserve-dependent trades; HKD return needs both endpoints. Account session returns use Modified Dietz with broker-reported USD deposits or withdrawals. Where only the current activity date is available, the flow is weighted at period end. If the valuation period or cash activity cannot be confirmed, returns are shown as unavailable. No HKD conversions are submitted to the USD-only brokerage account.

## Risk onboarding and Stock Explorer

A completed assessment unlocks the dashboard, Stock Explorer, personalized analysis and order workflows. Answers and the current step are saved to the account scope, including when editing through **Settings → Edit risk profile**. An unfinished edit leaves the last valid assessment active. Submitting revised answers creates a new target version and supersedes previous drafts. The app revalidates an active custom allocation and shows why it replaced one that no longer fits. Positions and approved orders remain in the broker ledger.

Search **Apple** in Stock Explorer to open AAPL directly in Replay. **Add to watchlist** only changes the watchlist. **Analyze in portfolio** selects the asset in the custom-weight comparison. The comparison uses the active target and the proposed allocation on the same window of 120–252 aligned completed sessions. It shows weights, annualized volatility and historical drawdown.

A restricted profile can model 5% AAPL as **Hypothetical**. The result explains the eligibility rule and links to the risk profile. The research cap for an individual stock is 5%. Activation checks the actual profile, including equity, cash, position, and volatility limits. A hypothetical result cannot activate or draft an order. **Use this allocation** versions only a compliant target. Any resulting draft still needs **Approve & Submit**.

## Returns, portfolio goals, and fill notifications

- The homepage calendar uses New York session dates. The detail shows the close in Hong Kong time and distinguishes zero, missing, pending, and closed days. USD daily P&L is closing equity less prior closing equity and net external cash inflow. The account calendar uses the equity series from [Alpaca daily portfolio history](https://docs.alpaca.markets/us/reference/getaccountportfoliohistory-1) and separately recorded cash deposits and withdrawals. The provider's P&L and return fields are unused. Replay uses a local synthetic equity series with a USD 1,000 deposit on November 25, 2025. Local Yahoo simulation records closing snapshots when opened after close with usable marks.
- Daily percentages use Modified Dietz when timing and a positive opening capital base are available. HKD returns use historical valuation and cash-flow timestamps. Date-only activity can supply the USD net cash flow and P&L, but the daily percentage is unavailable. The goal card shows cumulative USD investment P&L for the most recent contiguous period with verified records within the last year.
- Set or edit a goal in USD or HKD with a target date. The goal card compares equity to the target in that currency, shows the FX observation for HKD, and shows a surplus once the goal is reached.
- A broker-confirmed full fill creates one unread notification per account and brokerage order ID. Acknowledgements or partial fills update Orders without opening the completion modal. The modal shows execution amounts and waits for reconciled holdings when the position has not updated yet. Close, Escape, and **View order details** acknowledge the notification. An unread fill is available in Orders when the user returns.

## Notifications, review, and appearance

- Open the bell to see unread alerts for the current account and mode. The same-origin, authenticated notification stream sends change notices. The inbox reloads from SQLite and checks periodically when the stream disconnects. On a reverse proxy, turn off response buffering for `/api/notifications/stream`. Alerts remain available after reconnecting or refreshing. One ongoing risk episode updates its existing entry. Partial fills, broker rejections, and unresolved submissions link to Orders. A full fill uses the same read state for the inbox and completion modal.
- Alert actions recheck the linked plan, market observation, or order. An expired or replaced preview directs you to the latest plan. For a key-free demo, use Replay, complete the questionnaire with USD 50,000 investable funds and a USD 49,000 near-term withdrawal, then open the cash-floor alert. The sell preview shows the current USD shortfall, estimated gross proceeds, and projected shortfall after a full fill. Any follow-up purchase funded by the sale waits for broker-confirmed proceeds. Review actions open details. By default, only **Approve & Submit** can place the displayed order; an armed auto-trade policy can submit the same draft without a second confirmation.
- Market Shock Mode watches held and watchlisted symbols while the app has an open notification stream. With a fresh Alpaca IEX or SIP trade and a previous regular close from the same feed, it starts at an absolute 5% move and ends at 3% or at the session close. Set `TAVRENIQ_SHOCK_START` and `TAVRENIQ_SHOCK_END` to override those fractions. A shock pauses unsubmitted drafts for the affected symbol. Submitted orders continue through reconciliation. Delayed feeds and Replay playback do not trigger shock alerts.
- Settings saves language and gain/loss colors independently in the browser. Language defaults to a supported browser preference, with English as fallback. Saved alerts render from structured events in English or Hong Kong Traditional Chinese. Hong Kong display time and New York session dates retain their original meanings. Orders and execution amounts stay in USD.

Force a signal update via **Refresh signals** in the dashboard or run:

```sh
.venv/bin/python -m backend update-signals
```

The CLI writes signals to the configured SQLite file. After-close scheduling uses the same service. Run one FastAPI process for the shared upstream stream, stream tickets and in-process scheduler.

## Automated trading (opt-in)

Manual approval is the default. Auto trade is a second, independent switch: the server must opt in with `TAVRENIQ_AUTO_TRADE=true`, and the account owner must then arm it in **Settings → Automated trading**. Either switch turns it off. The server-side switch is checked again on every evaluation, so a restart or a configuration change cannot leave an unattended order path running.

- Defaults are dry run on, all four rebalance triggers, USD 25,000 per order, USD 50,000 per New York session, three submitted orders per session, evaluation every 60 seconds, and every eligible symbol. Narrow them with the `TAVRENIQ_AUTO_TRADE_*` variables.
- Automated submission still goes through the approval service. The draft must be the latest and unexpired, the trigger and whole-share quantity are recomputed, the quote must be fresh, the regular session must be open, no other order may be outstanding, and the Market Shock pause applies. The client order ID is derived from the draft, so a timed-out response is reconciled instead of sent twice.
- Dry run evaluates the plan, records the decision, and does not submit. The audit log records arming, disarming, dry runs, submissions, and guardrail blocks, with the symbol, side, quantity, notional and order reference.
- A routine draft that is still waiting for its Ridge signal is left for manual approval by default. Set `TAVRENIQ_AUTO_TRADE_ALLOW_WAITING_SIGNAL=true` to let auto trade submit it too.
- **Halt** disarms the mode and blocks evaluation until the owner resumes it. Three consecutive evaluation errors halt it automatically. No automated path can re-arm itself.
- Alpaca Live needs the separate `TAVRENIQ_AUTO_TRADE_LIVE=true`; Paper and local simulation do not. Replay makes a complete demonstration: arm the mode, run an evaluation with dry run on, turn dry run off, run it again, and the simulated order appears in Orders with an **Auto** tag and fills on a later poll.
- Run one API process. The scheduler and its evaluation lock are in-process; the ledger checks still serialise submissions, but a second process would evaluate independently and make the daily budget harder to reason about.

## Verification and deployment

Platform deployment (Render, Railway, a VPS, or Vercel in front of a remote API) is covered in [DEPLOY.md](DEPLOY.md). Vercel alone serves only the static frontend and cannot run the FastAPI API, SQLite file or scheduler, so `/api` calls fail there.

```sh
npm run check
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
npm run build
```

The production entry point serves the generated frontend and API together. Build output is generated into `dist/`. The existing Sites configuration still identifies that directory for static hosting. A static upload by itself cannot run the FastAPI or SQLite workflow. Serve the build and `/api` on the same origin through FastAPI or a reverse proxy that upgrades WebSocket connections on `/api/market/stream`.

To run the full stack in a container:

```sh
docker build -t tavreniq .
docker run --rm --env-file .env -p 127.0.0.1:8000:8000 -v tavreniq-data:/data tavreniq
```

The image runs as a non-root user with SQLite under `/data`. Use its mounted volume for persistence. Keep the unauthenticated local mode bound to loopback.
