# AquaPro

**Unified Multi-Agent AI Trading, Quantitative Backtesting & Capital Protection Platform for NSE/BSE**

AquaPro combines a 10-agent LangGraph research pipeline, deterministic multi-timeframe quantitative signal scanning, DhanHQ v2 historical and live WebSocket market feeds, historical signal backtesting, and an 8-layer capital protection engine behind a Next.js + FastAPI web workspace, CLI, and FastMCP server.

---

## Core Capabilities

- **Multi-Agent Research Pipeline (`tradingagents/`)**: 10-agent LangGraph debate workflow (Market, Social, News, Fundamentals → Bull/Bear → Research Manager → Trader → Risk Team → Portfolio Manager) with WebSocket streaming and persistent BM25 memory.
- **DhanHQ v2 Integration (`backend/brokers/`)**: Historical intraday/daily candle fetching with session-aware settlement caching, WebSocket live market feed (`quote` mode), startup `totp_pin` auto-authentication, holdings/company info, and local position synchronization.
- **20+ Technicals & 8-Layer Capital Guard (`aquapro/`)**:
  - `aquapro/indicators.py`: SMA/EMA, MACD, Parabolic SAR, ADX/+DI/-DI, RSI, Stochastic, CCI, Williams %R, Bollinger Bands, ATR, Keltner Channels, full-series Supertrend, OBV, VWAP, Fibonacci, Pivot Points, Ichimoku Cloud, S/R levels, reversal probability, and ATR stop-loss/target trade plans.
  - `aquapro/protection.py`: Position intelligence (`PROFIT`, `NEW_LOSS`, `MID_LOSS`, `DEEP_LOSS`, `VERY_DEEP`), sector concentration checks, 8-layer capital protection rules, and a SQLite 50/50 profit-to-savings vault.
  - `aquapro/ai_council.py`: Concurrent multi-LLM consensus voting with persistent self-learning weights.
- **Multi-Timeframe Charts, Paper Trading & Historical Backtesting (`/simulation`, `/charts`, `/recommendations`)**:
  - Interactive Lightweight Charts supporting `2h`, `4h`, and `1d` bars with inline trade plans (`SL`, `T1`, `T2`) and one-click paper trade launch.
  - Paper trade and 1-year historical signal backtest tracking across `+1d`, `+3d`, `+5d`, `+10d`, `+15d`, and `+30d` trading-day horizons, plus 4-strategy win-rate evaluation, sortable tables, and AI decision desk summaries.
- **Market Regime & 3-Layer Signal Calibration (`/signals`)**:
  - Market Regime Classifier (`BULL`, `BEAR`, `SIDEWAYS`, `HIGH_VOL`), FII/DII flows, economic/earnings calendar, Daily Trading Verdict (`GREEN` / `YELLOW` / `RED`) + calibration.
  - Individual and regime-conditional signal weight auto-tuning (live paper + historical backtest priors), Brier-score confidence calibration, shadow trade tracking, learning insights, and BM25 memory pruning.
- **Shared Market Cache (`backend/market_cache.py`)**: Thread-safe TTL OHLCV cache, historical universe cache, and batched downloader shared across Scanner, Recommender, Backtester, Daily Verdict, and Technicals.
- **CLI & MCP Server (`cli/`, `aquapro/mcp_server.py`)**: Typer CLI (`aquapro`) and on-demand `FastMCP` stdio server (`aquapro-mcp` / `aquapro mcp`), plus optional Charlotte browser MCP wrapper (`aquapro charlotte`).

---

## Architecture & Repository Layout

```text
AquaPro/
├── aquapro/          # Core technical indicators, 8-layer capital protection, AI council, trading floor, FastMCP server
├── backend/          # FastAPI API, auth/security middleware, DhanHQ v2 client, backtester, SQLite WAL persistence
│   └── routers/      # Modular REST & WebSocket routers (/api/*)
├── tradingagents/    # LangGraph multi-agent debate graph, LLM providers, BM25 agent memory
├── cli/              # Typer CLI entrypoints (`aquapro`)
├── frontend/         # Next.js 16 + React 19 + Tailwind CSS v4 + Lightweight Charts UI
├── deploy/           # Production systemd units, Nginx/Caddy configs, preflight validator, backup & deploy scripts
├── tests/            # Pytest suite covering auth, security hardening, DhanHQ v2, positions, and notifications
├── start.sh          # Local one-command dev launcher (backend :8000 + frontend :3000)
├── stop.sh           # Clean process shutdown for local dev servers
└── pyproject.toml    # Python package metadata and CLI/MCP console scripts
```

### Web Workspace Routes

| Route | Area | Purpose |
| :--- | :--- | :--- |
| `/` | Today | Trader's Desk overview, market regime, daily verdict & active summary |
| `/recommendations` | Discover | AI-free ranked trade ideas with `2h` / `4h` / `1d` timeframe & chart launch |
| `/dhan` | Discover | DhanHQ v2 data APIs, auth status, and CAS live feed controls |
| `/scanner` | Discover | Gap, volume, and breakout scans across NSE universes |
| `/strategies` | Discover | Support/Resistance and cyclical strategy evaluations |
| `/news` | Discover | RSS news aggregation and sentiment feed |
| `/technicals` | Analyze | 20+ technical indicators, ATR trade plan, and 8-layer capital guard |
| `/analysis` | Analyze | Live 10-agent LangGraph research pipeline & My Trades P&L journal (`?tab=history`) |
| `/equity-portfolio-analysis` | Analyze | Equity holdings and sector concentration review |
| `/charts` | Analyze | Interactive multi-timeframe (`2h`, `4h`, `1d`) candlestick charts |
| `/simulation` | Validate | Paper trades, 1Y historical signal backtest (`+1d..+30d`), auto-paper, 4-strategy evaluation |
| `/signals` | Validate | Signal weights & regime matrix, shadow trades, verdict/confidence calibration, memory admin |
| `/settings` | Settings | LLM providers & keys, AI Ops USD budget tracker, runtime guardrails & alerts |

---

## Prerequisites

- **Python** `>= 3.11.5`
- **Node.js** `20+` LTS (CI tests on Node `22`) and `npm`
- **SQLite 3** (built into Python; WAL mode enabled automatically)
- **API Keys**:
  - `GOOGLE_API_KEY` (required for Gemini-powered multi-agent analysis & AI brief features)
  - Optional: `ATLASPRO_DHAN_CLIENT_ID` and DhanHQ v2 credentials (`totp_pin`, `manual_token`, or `api_key_consent`) for DhanHQ live/historical feeds

---

## Local Development Quick Start

### 1. Configure Environment

```bash
cp .env.example .env
# Edit .env and set GOOGLE_API_KEY (and optional DhanHQ v2 credentials)
```

### 2. Install Dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt && pip install -e .

cd frontend && npm install && cd ..
```

### 3. Run Servers

#### One-Command Launcher (Recommended)
```bash
./start.sh   # Starts FastAPI (:8000) & Next.js (:3000), checks /api/health, tails logs
./stop.sh    # Cleanly stops both servers
```

#### Manual Startup
```bash
# Terminal 1 — FastAPI backend
source venv/bin/activate
uvicorn backend.app:app --reload \
  --reload-dir backend --reload-dir aquapro --reload-dir tradingagents \
  --host 127.0.0.1 --port 8000

# Terminal 2 — Next.js frontend
cd frontend
npm run dev -- --port 3000
```

Visit `http://localhost:3000`.

### 4. CLI & MCP Usage

```bash
aquapro quick RELIANCE --avg 2450 --qty 10
aquapro analyze
aquapro floor --tick
aquapro mcp                              # Start AquaPro FastMCP stdio server
aquapro charlotte --profile browse       # Start Charlotte browser MCP
```

Both `aquapro mcp` and `aquapro charlotte` run **on demand over stdio** when invoked by an MCP host/AI client (`.mcp.json` is gitignored so local paths stay private):

```json
{
  "mcpServers": {
    "aquapro": { "command": "aquapro-mcp", "args": [] },
    "charlotte": { "command": "npx", "args": ["-y", "@ticktockbent/charlotte", "--profile", "browse"] }
  }
}
```

---

## Configuration & Security Model

Key variables in [`.env.example`](.env.example) and [`deploy/.env.prod.example`](deploy/.env.prod.example):

| Variable | Description |
| :--- | :--- |
| `GOOGLE_API_KEY` | Google Gemini API key for multi-agent analysis and AI trade briefs |
| `TRADINGAGENTS_AUTH_MODE` | `local` (loopback open by default, optional login secret) or `public` (enforces session auth) |
| `FRONTEND_URL` | Required `https://...` canonical origin when `TRADINGAGENTS_AUTH_MODE=public` |
| `TRADINGAGENTS_AUTH_USERNAME` / `TRADINGAGENTS_AUTH_PASSWORD` | Login credentials for authenticated deployments (`>= 16` chars in production) |
| `ATLASPRO_DHAN_AUTH_MODE` | DhanHQ v2 auth mode: `totp_pin` (recommended for headless servers), `manual_token`, `api_key_consent`, or `auto` |
| `ATLASPRO_DHAN_CLIENT_ID` | DhanHQ client ID (plus `PIN`, `TOTP_SECRET`, `API_KEY`, `API_SECRET`, or `ACCESS_TOKEN`) |
| `NEXT_PUBLIC_API_URL` | Keep empty (`""`) when behind same-origin Nginx/Caddy reverse proxy so cookies and `wss://` streams stay first-party |

### Security Hardening Highlights
- Every `/api/*` HTTP endpoint and WebSocket stream is gated by [`AuthMiddleware`](backend/auth.py) before upgrading/accepting connections.
- Responses attach OWASP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `X-Request-ID`, `X-Process-Time-Ms`).
- Never commit `.env`, SQLite `*.db` files, or API credentials; see [`SECURITY.md`](SECURITY.md) for disclosure guidelines.

### Live trading
AquaPro runs in **paper-mode by default** (`AQUAPRO_LIVE_ENABLED=false`). Real broker order placement (`DhanClient.place_order`, `KiteClient.place_order`, `KiteClient.place_gtt_single_sell`, and live `auto_sell` execution) is blocked at runtime unless `AQUAPRO_LIVE_ENABLED` is explicitly set to `true`. Keep `AQUAPRO_LIVE_ENABLED=false` during research, backtesting, and UI verification, and flip it to `true` only after completing paper validation and confirming broker-side stop-loss rules.

### Live-mode checklist
Before setting `AQUAPRO_LIVE_ENABLED=true`, verify every item below:

- `AQUAPRO_LIVE_ENABLED=true` set explicitly in the target environment (default is `false`)
- `TRADINGAGENTS_LOCAL_AUTH_SECRET` (or `TRADINGAGENTS_AUTH_PASSWORD`) set when session auth is needed (mandatory on non-loopback binds)
- Bind address verified (`127.0.0.1` for single-user local deployments; never expose unauthenticated binds to LAN/internet)
- Dhan + Kite credentials (and Gemini API key) rotated within the last 30 days
- Holiday calendar (`tradingagents/utils/market_calendar.py::NSE_HOLIDAYS`) extended through next year
- Start at ≤1% of intended position size for the first two weeks while validating live execution parity against paper signals

---

## Production Deployment

Production templates and scripts live in [`deploy/`](deploy/) (full walkthrough in [`deploy/README.md`](deploy/README.md)):

- **Reverse Proxy**: [`deploy/Caddyfile`](deploy/Caddyfile) (automatic HTTPS) or [`deploy/nginx-aquapro.conf`](deploy/nginx-aquapro.conf) (TLS + `/api/auth/login` rate limiting), forwarding `/api/*` (HTTP + WebSockets) to `127.0.0.1:8000` and all other routes to `127.0.0.1:3000`.
- **Process Management**: [`deploy/aquapro-backend.service`](deploy/aquapro-backend.service) and [`deploy/aquapro-frontend.service`](deploy/aquapro-frontend.service).
  > **Important:** Keep uvicorn at `--workers 1`. Background loops (`live_cache_refresher`, `auto_scanner`), shared TTL caches, and active WebSocket task state reside in-process.
- **Pre-Flight Check & Build**:
  ```bash
  /opt/aquapro/.venv/bin/python deploy/preflight_prod.py
  bash deploy/deploy.sh
  ```
- **Automated SQLite WAL + Memory Backups**: [`deploy/backup.sh`](deploy/backup.sh) performs online-safe SQLite backups and archives agent memory.

### Health & Readiness Checks

- **Liveness:** `GET /api/health` → `{"status": "ok", "service": "aquapro"}`
- **Deep Readiness:** `GET /api/health?deep=true` → verifies SQLite connectivity & WAL journal mode, OHLCV cache stats, and DhanHQ configuration status (`"ok"` or `"degraded"`).

---

## Testing & CI

Continuous Integration runs via [`.github/workflows/tests.yml`](.github/workflows/tests.yml) on pushes and pull requests to `main`:

```bash
# Backend test suite
python -m pytest -q

# Frontend lint, typecheck & production build
cd frontend
npm run lint
npx tsc --noEmit
npm run build
```

---

## Contributing & License

- Contributions: See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`.github/pull_request_template.md`](.github/pull_request_template.md).
- License: Licensed under the **Apache License 2.0** — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

---

## Disclaimer

AquaPro is provided for research, market analysis, backtesting, and paper-trading education. It does not constitute financial or investment advice. Always validate strategies independently and manage live trading risk responsibly.
