# Deploying Tavreniq

Tavreniq is a single-origin FastAPI application. The API serves the built frontend from
`dist/`, keeps SQLite on local disk, runs an in-process signal scheduler and uses an HTTP
stream plus a WebSocket for live market data.

**Vercel alone cannot host it.** A Vercel project only builds and serves static files, so
`/api/*` there returns 404 and the dashboard shows “Tavreniq’s API is unavailable”. Put the
FastAPI process on a host that runs long-lived containers, or keep Vercel only as a proxy in
front of that host.

## Option 1 · Render (recommended, free tier works)

### Blueprint

1. Push the repository (this file and `render.yaml` must be on the default branch).
2. In Render choose **New → Blueprint** and connect the repository.
3. Apply the generated service. The first Docker build installs pandas, SciPy and
   scikit-learn, so it takes a few minutes.
4. Open the generated `https://<name>.onrender.com` URL.

### Manual service

1. **New → Web Service**, connect the repository.
2. Language: **Docker**. Dockerfile: `./Dockerfile`. Health check: `/api/health`.
3. Environment variables:

| Variable | Value | Why |
| --- | --- | --- |
| `TAVRENIQ_DATA` | `replay` | Deterministic dataset; no vendor keys. |
| `TAVRENIQ_BROKER` | `local` | Local paper simulation, no real orders. |
| `TAVRENIQ_DB` | `/data/tavreniq.sqlite3` | SQLite file inside the container. |
| `TAVRENIQ_AUTO_TRADE` | `true` (optional) | Makes the automated-trading panel usable; it still starts disarmed. |
| `TAVRENIQ_AUTO_TRADE_DRY_RUN` | `true` | New accounts evaluate without submitting. |

Render injects `PORT`; the Dockerfile already listens on it.

Free instances spin down when idle and `/data` is ephemeral: the SQLite file (orders,
audit log, settings) resets on restart or redeploy. For a persistent demo add a paid disk
mounted at `/data`, or move to Railway with a volume.

## Option 2 · Railway

1. **New Project → Deploy from GitHub repo**; Railway detects the Dockerfile.
2. Add the same variables as above.
3. Add a **Volume** mounted at `/data` so the database survives deploys.
4. **Settings → Networking → Generate Domain**, then open it.

Railway also injects `PORT`.

## Option 3 · Any Docker host or VPS

```sh
docker build -t tavreniq .
docker run -d --restart unless-stopped --name tavreniq \
  -p 80:8000 \
  -e TAVRENIQ_DATA=replay -e TAVRENIQ_BROKER=local \
  -e TAVRENIQ_DB=/data/tavreniq.sqlite3 \
  -v tavreniq-data:/data \
  tavreniq
```

Terminate TLS in front of it (Caddy, nginx, or the platform) and keep the process count at
one; the scheduler and its lock are in-process.

## Option 4 · Keep Vercel as a proxy to a remote API

Deploy the backend with Option 1–3 first, then add `vercel.json` at the repository root:

```json
{
  "rewrites": [
    { "source": "/api/:path*", "destination": "https://YOUR-BACKEND.onrender.com/api/:path*" }
  ]
}
```

Keep the Vercel build command `npm run build` and output directory `dist`.

This keeps the Vercel URL, but proxying has limits:

- `/api/market/stream` is a WebSocket used only when Alpaca data credentials are configured.
  Replay mode does not need it; live mode through Vercel will not work.
- The notification stream is server-sent events. If the proxy buffers it, the inbox falls
  back to polling, which costs freshness but not data.
- Mutations carry `X-Tavreniq-Action: 1` and rely on `Sec-Fetch-Site` not being `cross-site`.
  A same-origin browser request usually survives the rewrite; if approvals return 403,
  serve the frontend from the backend origin instead.
- If you enable `TAVRENIQ_USER`/`TAVRENIQ_PASSWORD`, the proxy must forward `Authorization`.
  Test sign-in through the Vercel URL before sharing it.
- Free backends sleep. A Vercel request that wakes one can exceed the proxy timeout; open the
  backend URL once to warm it up.

### Why not a Vercel Python function?

The API depends on a writable SQLite file, an in-process scheduler and a WebSocket, and the
image includes pandas, SciPy and scikit-learn. Vercel Functions have an ephemeral `/tmp`,
freeze between requests and do not terminate WebSocket upgrades, so orders, the audit log and
the scheduler would be unreliable even if the bundle fit the size limit.

## Public-demo checklist

- `TAVRENIQ_BROKER=local` and `TAVRENIQ_DATA=replay` mean no brokerage credentials and no
  real orders. Visitors can change the demo profile and place simulated orders; restart the
  service (or point `TAVRENIQ_DB` at a fresh file) to reset the account.
- Never put Alpaca keys or `TAVRENIQ_ENABLE_LIVE=true` on a public demo.
- For real Paper trading set `TAVRENIQ_USER` and a password of at least 16 characters behind
  HTTPS, and leave `TAVRENIQ_AUTO_TRADE_LIVE=false`.
- Auto trade is still gated twice: `TAVRENIQ_AUTO_TRADE=true` on the server and **Enable** in
  Settings. Halt wins over an in-flight evaluation.

## Verify a deployment

```sh
curl https://YOUR-HOST/api/health      # {"status":"ok"}
curl https://YOUR-HOST/api/config      # mode, session, onboarding_complete
```

Open the root URL and complete the risk questionnaire. A healthy deployment can load
`/api/portfolio` and `/api/market/bars`; a static-only deployment cannot.
