# AquaPro — Unified Multi-Agent AI Trading & Capital Protection Suite (NSE/BSE)

**AquaPro** unifies multi-agent AI research, deterministic quantitative scanning, DhanHQ v2 market data, 1-year historical signal backtesting, and an 8-layer capital protection engine into a single NSE/BSE trading intelligence platform:

1. **Multi-Agent Research, Regime & Calibration Engine**:
   - 10-agent LangGraph debate pipeline (Market, Social, News, Fundamentals → Bull/Bear → Research Manager → Trader → Risk Team → Portfolio Manager)
   - Market Regime Classifier (`BULL` / `BEAR` / `SIDEWAYS` / `HIGH_VOL`)
   - FII/DII Daily Flows, Economic & Earnings Calendar, Daily Trading Verdict (`GREEN` / `YELLOW` / `RED`) + Verdict Calibration
   - Signal Performance Auto-Tuner (3-layer conditional regime weights), Confidence Calibration (Brier score), Shadow Trades, Sector Concentration, BM25 Memory Decay/Pruning
   - **DhanHQ v2** data & live feed integration (with startup auto-auth), local position tracking, equity portfolio review, and Telegram alerts
2. **20+ Technicals, 8-Layer Capital Guard & Self-Learning Council**:
   - `aquapro/indicators.py`: SMA/EMA, MACD, Parabolic SAR, ADX/+DI/-DI, RSI, Stochastic, CCI, Williams %R, Bollinger Bands, ATR, Keltner, full-series Supertrend, OBV, VWAP, Fibonacci, Pivot Points, Ichimoku Cloud, S/R, Reversal Probability, and ATR Stop-Loss/Target plans
   - `aquapro/protection.py`: Position Intelligence (`PROFIT`, `NEW_LOSS`, `MID_LOSS`, `DEEP_LOSS`, `VERY_DEEP`), Sector Health, 8-Layer Capital Protection Engine, and SQLite 50/50 Profit-to-Savings Vault
   - `aquapro/ai_council.py`: Concurrent multi-LLM consensus voting (Gemini, OpenAI, Anthropic, Groq, OpenRouter) with persistent self-learning weights
3. **1-Year Historical Signal Backtest & Consolidated Web Hubs**:
   - **Simulation & Backtest (`/simulation`)**: Paper trading tracker, 1-year date-picker Historical Signal Backtest (+15d / +30d forward outcomes across `BUY` / `SHORT` / `ALL`), Live Auto-Paper Forward Testing, and 4-Strategy win-rate evaluation
   - **Deep Analysis (`/analysis`)**: Live 10-agent AI pipeline execution + My Trades & P&L Journal (`?tab=history`)
   - **Signal Calibration (`/signals`)**: Conditional Signal Weights & Regime Breakdown, Shadow Trades, Verdict Calibration, Confidence Calibration, and Learning Insights & Memory Admin
   - **Compact Settings (`/settings`)**: LLM Providers & Keys, AI Ops & USD Budget Tracker, Runtime Guardrails, and Gemini Cost Reference
4. **CLI & MCP Ecosystem**:
   - `aquapro/trading_floor.py`: CLI/MCP simulated persona engine (`aquapro floor --tick`)
   - `aquapro/mcp_server.py`: Unified `FastMCP` stdio server (`aquapro-mcp` / `aquapro mcp`)
5. **Shared Optimization Layer**:
   - `backend/market_cache.py`: Thread-safe TTL OHLCV cache, historical universe cache, and batched downloader shared across Scanner, Recommender, Historical Backtest, Daily Verdict, and Technicals.

---

## Quick Start

### One-Command Start / Stop (Recommended)
```bash
./start.sh   # Starts backend (:8000) & frontend (:3000), clears stale .next/dev, tails logs
./stop.sh    # Cleanly stops both servers
```

### Manual Setup

#### 1. Python Backend & CLI
```bash
python3 -m venv venv
source venv/bin/activate   # or .venv\Scripts\activate on Windows
pip install -r requirements.txt && pip install -e .
uvicorn backend.app:app --reload \
  --reload-dir backend --reload-dir aquapro --reload-dir tradingagents \
  --port 8000
```

#### 2. Next.js Frontend
```bash
cd frontend
npm install
npm run dev -- --port 3000
```
Open `http://localhost:3000` (or reverse-proxy behind Caddy using [deploy/Caddyfile](deploy/Caddyfile)).

#### 3. CLI & MCP Servers (AquaPro + Charlotte)
```bash
aquapro quick RELIANCE --avg 2450 --qty 10
aquapro floor --tick
aquapro mcp
aquapro charlotte --profile browse   # Charlotte browser MCP (replaces Playwright MCP)
```
Workspace MCP configs are provided in [.mcp.json](.mcp.json) and [.vscode/mcp.json](.vscode/mcp.json) with both `aquapro` and `@ticktockbent/charlotte`.
