# AquaPro — Unified Multi-Agent AI Trading & Capital Protection Suite (NSE/BSE)

**AquaPro** unifies and optimizes the best capabilities from three open-source AI trading repositories (`TradeAgents-multi-agent-ai-trading`, `Stock-Trading-Agent / DEV_14`, and `indian-trading-agent`) into a single full-stack platform:

1. **Multi-Agent Research, Regime & Calibration Engine** (from *IndianTradingAgent* / *TauricResearch TradingAgents*):
   - 10-agent LangGraph debate pipeline (Market, Social, News, Fundamentals → Bull/Bear → Research Manager → Trader → Risk Team → Portfolio Manager)
   - Market Regime Classifier (`BULL` / `BEAR` / `SIDEWAYS` / `HIGH_VOL`)
   - FII/DII Daily Flows, Economic & Earnings Calendar, Daily Trading Verdict (`GREEN` / `YELLOW` / `RED`) + Verdict Calibration
   - Signal Performance Auto-Tuner (3-layer conditional regime weights), Confidence Calibration (Brier score), Shadow Trades, Sector Concentration, BM25 Memory Decay/Pruning
   - Read-only Zerodha Kite holdings sync & Telegram alerts
2. **20+ Technicals, 8-Layer Capital Guard & Self-Learning Council** (from *Stock-Trading-Agent / DEV_14 v4*):
   - `aquapro/indicators.py`: SMA/EMA, MACD, Parabolic SAR, ADX/+DI/-DI, RSI, Stochastic, CCI, Williams %R, Bollinger Bands, ATR, Keltner, full-series Supertrend, OBV, VWAP, Fibonacci, Pivot Points, Ichimoku Cloud, S/R, Reversal Probability, and ATR Stop-Loss/Target plans
   - `aquapro/protection.py`: Position Intelligence (`PROFIT`, `NEW_LOSS`, `MID_LOSS`, `DEEP_LOSS`, `VERY_DEEP`), Sector Health, 8-Layer Capital Protection Engine, and SQLite 50/50 Profit-to-Savings Vault
   - `aquapro/ai_council.py`: Concurrent multi-LLM consensus voting (Gemini, OpenAI, Anthropic, Groq, OpenRouter) with persistent self-learning weights
3. **Autonomous Multi-Persona Trading Floor & MCP Ecosystem** (from *TradeAgents*):
   - `aquapro/trading_floor.py`: 4 autonomous simulated INR personas (**Warren**, **George**, **Ray**, **Cathie**) with SQLite persistence, Market-Open Trading vs Market-Closed Research modes, and OHLCV portfolio candlestick aggregation
   - `aquapro/mcp_server.py`: Unified `FastMCP` stdio server (`aquapro-mcp` / `aquapro mcp`)
4. **Shared Optimization Layer**:
   - `backend/market_cache.py`: Thread-safe TTL OHLCV cache & batched downloader shared across Scanner, Recommender, Daily Verdict, Technicals, and Trading Floor.

---

## Quick Start

### 1. Python Backend & CLI
```bash
uv venv .venv
.venv\Scripts\activate   # or source .venv/bin/activate
uv pip install -e ".[dev]"
uvicorn backend.app:app --reload --port 8000
```

### 2. Next.js Frontend
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:3000`.

### 3. CLI & MCP Servers (AquaPro + Charlotte)
```bash
aquapro quick RELIANCE --avg 2450 --qty 10
aquapro floor --tick
aquapro mcp
aquapro charlotte --profile browse   # Charlotte browser MCP (replaces Playwright MCP)
```
Workspace MCP configs are provided in [.mcp.json](.mcp.json) and [.vscode/mcp.json](.vscode/mcp.json) with both `aquapro` and `@ticktockbent/charlotte`.
