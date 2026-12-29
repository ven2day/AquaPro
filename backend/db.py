"""SQLite database for application state.

The database is intentionally a single-user/shared store.  It contains broker
credentials and portfolio data for the configured local installation; it is
not a multi-tenant account database.  ``TRADINGAGENTS_HOME`` is resolved for
each connection so tests and isolated local instances can select their own
state directory without re-importing this module.
"""

import base64
import hashlib
import sqlite3
import os
import json
import threading
from datetime import datetime
from contextlib import contextmanager
from cryptography.fernet import Fernet, InvalidToken

DEFAULT_HOME = os.path.join(os.path.expanduser("~"), ".tradingagents")
_DB_STATE_LOCK = threading.RLock()
_WAL_INITIALIZED_PATHS: set[str] = set()
_SCHEMA_READY_PATHS: set[str] = set()
_MIGRATED_PAPER_TRADE_PATHS: set[str] = set()
_MIGRATED_RECOMMENDER_BT_PATHS: set[str] = set()
_CIPHER_CACHE: dict[str, Fernet] = {}

_SECRET_PREFIX = "enc:v1:"
_SECRET_EXACT_KEYS = frozenset({
    "dhan_access_token",
    "dhan_api_key",
    "dhan_api_secret",
    "dhan_pin",
    "dhan_totp_secret",
    "kite_api_key",
    "kite_api_secret",
    "kite_access_token",
    "telegram_bot_token",
    "tredye_password",
    "tredye_cookie",
})


def _is_secret_setting_key(key: str) -> bool:
    return key in _SECRET_EXACT_KEYS or key.startswith("api_key_")


def _resolve_cipher(db_path: str) -> Fernet:
    env_key = (os.getenv("AQUAPRO_DB_ENCRYPTION_KEY") or os.getenv("TRADINGAGENTS_DB_ENCRYPTION_KEY") or "").strip()
    if env_key:
        cache_id = f"env:{hashlib.sha256(env_key.encode('utf-8')).hexdigest()[:16]}"
        with _DB_STATE_LOCK:
            cached = _CIPHER_CACHE.get(cache_id)
            if cached is not None:
                return cached
            try:
                cipher = Fernet(env_key.encode("ascii"))
            except Exception:
                derived = base64.urlsafe_b64encode(hashlib.sha256(env_key.encode("utf-8")).digest())
                cipher = Fernet(derived)
            _CIPHER_CACHE[cache_id] = cipher
            return cipher

    key_dir = os.path.dirname(os.path.abspath(db_path))
    key_file = os.path.join(key_dir, ".db_secret_key")
    cache_id = f"file:{key_file}"
    with _DB_STATE_LOCK:
        cached = _CIPHER_CACHE.get(cache_id)
        if cached is not None and os.path.exists(key_file):
            return cached
        os.makedirs(key_dir, mode=0o700, exist_ok=True)
        raw_key: bytes | None = None
        if os.path.exists(key_file):
            try:
                with open(key_file, "rb") as fh:
                    raw_key = fh.read().strip()
                Fernet(raw_key)
            except Exception:
                raw_key = None
        if not raw_key:
            raw_key = Fernet.generate_key()
            fd = os.open(key_file, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            try:
                os.write(fd, raw_key)
            finally:
                os.close(fd)
            try:
                os.chmod(key_file, 0o600)
            except OSError:
                pass
        cipher = Fernet(raw_key)
        _CIPHER_CACHE[cache_id] = cipher
        return cipher


def _encrypt_setting(key: str, value: str, db_path: str) -> str:
    if not _is_secret_setting_key(key) or not value or value.startswith(_SECRET_PREFIX):
        return value
    cipher = _resolve_cipher(db_path)
    token = cipher.encrypt(value.encode("utf-8")).decode("ascii")
    return f"{_SECRET_PREFIX}{token}"


def _decrypt_setting(key: str, value: str | None, db_path: str) -> str | None:
    if value is None or not value.startswith(_SECRET_PREFIX):
        return value
    cipher = _resolve_cipher(db_path)
    try:
        plain = cipher.decrypt(value[len(_SECRET_PREFIX):].encode("ascii"))
        return plain.decode("utf-8")
    except InvalidToken:
        return None


def _migrate_plaintext_secrets(db_path: str) -> None:
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            k, v = row["key"], row["value"]
            if _is_secret_setting_key(k) and v and not str(v).startswith(_SECRET_PREFIX):
                enc = _encrypt_setting(k, str(v), db_path)
                conn.execute("UPDATE settings SET value = ? WHERE key = ?", (enc, k))


def get_db_path() -> str:
    """Return the configured SQLite path, honoring runtime env changes."""
    home = os.getenv("AQUAPRO_HOME") or os.getenv("TRADINGAGENTS_HOME") or DEFAULT_HOME
    return os.path.join(os.path.abspath(os.path.expanduser(home)), "trading_agent.db")


def get_models_dir() -> str:
    """Return directory for persisted ML artifacts, honoring runtime home overrides."""
    home = os.getenv("AQUAPRO_HOME") or os.getenv("TRADINGAGENTS_HOME") or DEFAULT_HOME
    return os.path.join(os.path.abspath(os.path.expanduser(home)), "models")


# Compatibility for callers that display the default path. Database I/O uses
# get_db_path() so temporary test homes work even when env is set after import.
DB_PATH = get_db_path()


def _restrict_permissions(db_path: str) -> None:
    """Keep the state directory and DB private to the current OS user.

    The DB stores LLM API keys and Kite/Telegram credentials in plain text, so
    other accounts on the machine must not be able to read it. The directory is
    only tightened when it is the app's own default home; a custom
    TRADINGAGENTS_HOME is left as the operator configured it.
    """
    state_dir = os.path.dirname(db_path)
    try:
        if os.path.abspath(state_dir) == os.path.abspath(DEFAULT_HOME):
            os.chmod(state_dir, 0o700)
        if not os.path.exists(db_path):
            # Create the file 0600 up front so it is never briefly world-readable.
            os.close(os.open(db_path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(db_path, 0o600)
    except OSError:
        pass  # best effort, e.g. on filesystems without POSIX permissions


def ensure_db():
    db_path = get_db_path()
    norm_path = os.path.abspath(db_path)
    if os.path.exists(db_path):
        with _DB_STATE_LOCK:
            if norm_path in _SCHEMA_READY_PATHS:
                return
    else:
        with _DB_STATE_LOCK:
            _WAL_INITIALIZED_PATHS.discard(norm_path)
            _SCHEMA_READY_PATHS.discard(norm_path)
            _MIGRATED_PAPER_TRADE_PATHS.discard(norm_path)
            _MIGRATED_RECOMMENDER_BT_PATHS.discard(norm_path)
    os.makedirs(os.path.dirname(db_path), mode=0o700, exist_ok=True)
    _restrict_permissions(db_path)
    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS watchlist (
                ticker TEXT PRIMARY KEY,
                exchange TEXT DEFAULT 'NSE',
                name TEXT,
                added_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS analysis_history (
                task_id TEXT PRIMARY KEY,
                ticker TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                signal TEXT,
                market_report TEXT,
                sentiment_report TEXT,
                news_report TEXT,
                fundamentals_report TEXT,
                investment_plan TEXT,
                trader_investment_plan TEXT,
                final_trade_decision TEXT,
                bull_history TEXT,
                bear_history TEXT,
                risk_aggressive_history TEXT,
                risk_conservative_history TEXT,
                risk_neutral_history TEXT,
                stats TEXT,
                duration_seconds REAL,
                entry_price REAL,
                exit_price REAL,
                pnl_amount REAL,
                pnl_pct REAL,
                pnl_status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS backtest_runs (
                backtest_id TEXT PRIMARY KEY,
                ticker TEXT NOT NULL,
                initial_capital REAL DEFAULT 100000,
                position_size_pct REAL DEFAULT 10,
                enable_learning BOOLEAN DEFAULT 0,
                total_trades INTEGER DEFAULT 0,
                winning_trades INTEGER DEFAULT 0,
                losing_trades INTEGER DEFAULT 0,
                total_return_pct REAL DEFAULT 0,
                max_drawdown_pct REAL DEFAULT 0,
                final_portfolio_value REAL,
                status TEXT DEFAULT 'running',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS backtest_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                backtest_id TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                ticker TEXT NOT NULL,
                signal TEXT,
                entry_price REAL,
                exit_price REAL,
                pnl_amount REAL,
                pnl_pct REAL,
                cumulative_pnl REAL,
                portfolio_value REAL,
                duration_seconds REAL,
                FOREIGN KEY (backtest_id) REFERENCES backtest_runs(backtest_id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            -- Equity portfolio reviews are snapshots of explicitly selected
            -- local positions or a read-only Kite holdings fetch.
            CREATE TABLE IF NOT EXISTS equity_portfolio_reviews (
                review_id TEXT PRIMARY KEY,
                review_date TEXT NOT NULL,
                holdings_json TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                insights_json TEXT NOT NULL,
                model_metadata_json TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- Manual and explicitly synced Kite positions share a symbol and
            -- exchange key. A Kite sync never replaces a manual row.
            CREATE TABLE IF NOT EXISTS positions (
                tradingsymbol TEXT NOT NULL,
                exchange TEXT NOT NULL DEFAULT 'NSE',
                isin TEXT,
                product TEXT,
                quantity REAL NOT NULL DEFAULT 0,
                t1_quantity REAL DEFAULT 0,
                average_price REAL NOT NULL DEFAULT 0,
                last_price REAL,
                close_price REAL,
                invested_value REAL,
                current_value REAL,
                pnl REAL,
                pnl_pct REAL,
                day_change REAL,
                day_change_pct REAL,
                source TEXT NOT NULL DEFAULT 'manual',
                notes TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (tradingsymbol, exchange)
            );

            -- Paper trading: virtual trades opened from recommendations
            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                source TEXT,                        -- "recommendation" | "manual" | "scanner" | "ai_analysis"
                strategy TEXT,                      -- Human-readable: "Recommendation Engine", "Gap Scanner", "AI Pipeline", etc.
                direction TEXT,                     -- "LONG" | "SHORT"
                signal TEXT,                        -- BUY, STRONG BUY, etc.
                timeframe TEXT DEFAULT '1d',        -- "1d" | "4h" | "2h"
                score REAL,                         -- from recommendation engine
                confidence TEXT,                    -- HIGH | MEDIUM | LOW
                success_probability INTEGER,
                triggered_signals TEXT,             -- JSON: list of specific signal names that fired
                entry_price REAL NOT NULL,
                quantity INTEGER DEFAULT 1,
                capital_inr REAL,
                current_price REAL,
                close_price REAL,
                closed_pnl_pct REAL,
                closed_at TEXT,
                stop_loss REAL,
                target_1 REAL,
                target_2 REAL,
                entry_date TEXT DEFAULT (date('now')),
                entry_datetime TEXT DEFAULT (datetime('now')),
                price_1d REAL,                      -- price 1 trading day later
                price_3d REAL,
                price_5d REAL,
                price_10d REAL,
                price_15d REAL,
                price_30d REAL,
                pnl_1d_pct REAL,
                pnl_3d_pct REAL,
                pnl_5d_pct REAL,
                pnl_10d_pct REAL,
                pnl_15d_pct REAL,
                pnl_30d_pct REAL,
                status TEXT DEFAULT 'active',       -- active | expired | manually_closed
                notes TEXT,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- Daily Verdict snapshots — measures whether the verdict actually predicted Nifty's move
            CREATE TABLE IF NOT EXISTS verdict_history (
                snapshot_date TEXT PRIMARY KEY,         -- YYYY-MM-DD (one row per day)
                verdict TEXT NOT NULL,                  -- GREEN | YELLOW | RED
                label TEXT,
                action TEXT,
                caution_count INTEGER,
                favorable_count INTEGER,
                caution_flags TEXT,                     -- JSON list
                favorable_flags TEXT,                   -- JSON list
                position_size_pct REAL,
                max_trades_today INTEGER,
                min_conviction TEXT,
                nifty_close REAL,                       -- Nifty close on snapshot_date
                nifty_close_1d REAL,                    -- Nifty close 1 trading day later
                nifty_close_3d REAL,
                nifty_close_5d REAL,
                nifty_return_1d_pct REAL,
                nifty_return_3d_pct REAL,
                nifty_return_5d_pct REAL,
                outcome_1d TEXT,                        -- predicted_correctly | predicted_wrong | neutral
                outcome_3d TEXT,
                outcome_5d TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- Shadow trades: every STRONG BUY (and HIGH-conviction BUY) the recommender produces is
            -- auto-tracked here, regardless of whether the user clicked Track. Lets us measure the
            -- recommender's true win rate independent of user filtering, and detect false negatives
            -- (good picks the user skipped).
            CREATE TABLE IF NOT EXISTS shadow_trades (
                ticker TEXT NOT NULL,
                signal_date TEXT NOT NULL,              -- YYYY-MM-DD: when the rec was generated
                signal TEXT,                            -- STRONG BUY | BUY
                score REAL,
                confidence TEXT,                        -- HIGH | MEDIUM | LOW
                success_probability INTEGER,
                triggered_signals TEXT,                 -- JSON list (same shape as paper_trades)
                regime_at_entry TEXT,
                entry_price REAL NOT NULL,
                price_1d REAL,
                price_3d REAL,
                price_5d REAL,
                price_10d REAL,
                pnl_1d_pct REAL,
                pnl_3d_pct REAL,
                pnl_5d_pct REAL,
                pnl_10d_pct REAL,
                user_tracked INTEGER DEFAULT 0,         -- 1 if user also opened a paper_trade for this ticker on this day
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (ticker, signal_date)       -- idempotent: one shadow per ticker per day
            );

            -- Historical backtest of the recommendation engine
            CREATE TABLE IF NOT EXISTS recommender_backtests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                ticker TEXT NOT NULL,
                signal TEXT,
                score REAL,
                confidence TEXT,
                success_probability INTEGER,
                entry_price REAL,
                return_1d REAL,
                return_3d REAL,
                return_5d REAL,
                return_10d REAL,
                return_15d REAL,
                return_30d REAL,
                outcome_1d TEXT,                    -- win | loss | breakeven
                outcome_5d TEXT,
                outcome_15d TEXT,
                outcome_30d TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );

            -- AquaPro: Self-learning AI Council model weights
            CREATE TABLE IF NOT EXISTS aquapro_council_weights (
                model_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                model_name TEXT NOT NULL,
                weight REAL NOT NULL DEFAULT 1.0,
                wins INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- AquaPro: 50/50 Profit-to-Savings sweep ledger
            CREATE TABLE IF NOT EXISTS aquapro_savings_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                realized_profit_inr REAL NOT NULL,
                savings_transferred_inr REAL NOT NULL,
                trading_reinvested_inr REAL NOT NULL,
                notes TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );

            -- AquaPro: Persisted daily risk state (L1 daily loss & trade count)
            CREATE TABLE IF NOT EXISTS risk_daily_state (
                account_id TEXT NOT NULL,
                trading_day TEXT NOT NULL,
                day_pnl_pct REAL NOT NULL DEFAULT 0.0,
                day_trades INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (account_id, trading_day)
            );

            -- AquaPro: Autonomous Multi-Persona Trading Floor accounts
            CREATE TABLE IF NOT EXISTS aquapro_floor_accounts (
                name TEXT PRIMARY KEY,
                persona TEXT NOT NULL,
                model_name TEXT NOT NULL,
                balance REAL NOT NULL,
                initial_balance REAL NOT NULL DEFAULT 100000.0,
                strategy TEXT NOT NULL DEFAULT '',
                holdings_json TEXT NOT NULL DEFAULT '{}',
                transactions_json TEXT NOT NULL DEFAULT '[]',
                portfolio_series_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- AquaPro: Trading Floor execution & research logs
            CREATE TABLE IF NOT EXISTS aquapro_floor_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_name TEXT NOT NULL,
                log_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            );

            -- Zero-cost Auto-Scanner persisted alerts (Short-Term vs Long-Term)
            CREATE TABLE IF NOT EXISTS auto_scan_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_id TEXT NOT NULL,
                ticker TEXT NOT NULL,
                horizon TEXT NOT NULL DEFAULT 'SHORT_TERM',
                setup_type TEXT,
                direction TEXT,
                score REAL,
                confidence TEXT,
                success_probability INTEGER,
                ltp REAL,
                entry_limit REAL,
                stop_loss REAL,
                target_1 REAL,
                reasons_json TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );

            -- Next-Day Paper Order Queue (09:15 AM IST virtual orders — never real broker orders)
            CREATE TABLE IF NOT EXISTS staged_paper_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                horizon TEXT NOT NULL DEFAULT 'SHORT_TERM',
                side TEXT NOT NULL DEFAULT 'BUY',
                order_type TEXT NOT NULL DEFAULT 'LIMIT',
                limit_price REAL NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                stop_loss REAL,
                target_price REAL,
                source TEXT DEFAULT 'manual',
                notes TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                filled_price REAL,
                filled_trade_id INTEGER,
                filled_at TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- Persistent OHLCV market cache so restarts preserve fetched prices & timestamps
            CREATE TABLE IF NOT EXISTS market_ohlcv_cache (
                cache_key TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                period TEXT NOT NULL,
                interval TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'yfinance',
                fetched_at TEXT NOT NULL,
                fetched_at_ist TEXT,
                latest_bar TEXT,
                bars INTEGER NOT NULL DEFAULT 0,
                ohlcv_json TEXT NOT NULL,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- User-uploaded custom CSV stock universes
            CREATE TABLE IF NOT EXISTS custom_universes (
                slug TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                symbols_json TEXT NOT NULL,
                symbol_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- High-speed L3 persisted JSON cache for sub-5ms trading reads
            CREATE TABLE IF NOT EXISTS fast_kv_cache (
                cache_key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                expires_at REAL NOT NULL,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- NSE Bhavcopy daily institutional Delivery Qty & Delivery % cache (EQ series)
            CREATE TABLE IF NOT EXISTS nse_delivery_cache (
                symbol TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                close_price REAL,
                ttl_trd_qty REAL,
                deliv_qty REAL,
                deliv_pct REAL,
                PRIMARY KEY (symbol, trade_date)
            );

            -- Strategy Forward-Testing & Auto-Paper Trades Ledger (Paper-Only, ₹0 AI)
            CREATE TABLE IF NOT EXISTS forward_test_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                strategy TEXT NOT NULL,
                universe TEXT NOT NULL DEFAULT 'nifty50',
                ticker TEXT NOT NULL,
                direction TEXT NOT NULL DEFAULT 'LONG',
                signal_date TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                entry_price REAL NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                capital_allocated REAL NOT NULL DEFAULT 20000.0,
                stop_loss_price REAL NOT NULL,
                target_price REAL NOT NULL,
                hold_days_target INTEGER NOT NULL DEFAULT 3,
                trading_days_held INTEGER NOT NULL DEFAULT 0,
                current_price REAL,
                exit_price REAL,
                exit_date TEXT,
                exit_reason TEXT,
                slippage_pct REAL NOT NULL DEFAULT 0.15,
                gross_pnl_pct REAL DEFAULT 0.0,
                net_pnl_pct REAL DEFAULT 0.0,
                net_pnl_inr REAL DEFAULT 0.0,
                regime_at_entry TEXT,
                setup_details TEXT,
                paper_trade_id INTEGER,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- AI Ops per-call token & USD cost ledger ($30 default spending cap)
            CREATE TABLE IF NOT EXISTS ai_ops_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL DEFAULT 'google',
                model TEXT NOT NULL,
                operation TEXT NOT NULL DEFAULT 'llm_call',
                ticker TEXT,
                tokens_in INTEGER NOT NULL DEFAULT 0,
                tokens_out INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL DEFAULT 0.0,
                cost_inr REAL NOT NULL DEFAULT 0.0,
                latency_ms REAL,
                status TEXT NOT NULL DEFAULT 'ok',
                created_at TEXT DEFAULT (datetime('now'))
            );

            -- Swing Predictor v2 live ledger & auto-graded 5D/10D/20D/Triple-Barrier outcomes
            CREATE TABLE IF NOT EXISTS swing_predictions (
                ticker TEXT NOT NULL,
                prediction_date TEXT NOT NULL,
                price_at_pred REAL NOT NULL,
                forecast_bias TEXT NOT NULL,
                conviction_tier TEXT NOT NULL,
                model_version TEXT NOT NULL DEFAULT 'lgbm_v2',
                prob_up_5d REAL,
                prob_up_10d REAL,
                prob_up_20d REAL,
                prob_triple_barrier REAL,
                expected_10d_median_pct REAL,
                atr_14 REAL,
                target_price REAL,
                stop_price REAL,
                hmm_state TEXT,
                vcp_score REAL,
                deliv_zscore REAL,
                mansfield_rs_pct REAL,
                drivers_json TEXT,
                actual_5d_price REAL,
                actual_5d_ret_pct REAL,
                hit_5d INTEGER,
                actual_10d_price REAL,
                actual_10d_ret_pct REAL,
                hit_10d INTEGER,
                actual_20d_price REAL,
                actual_20d_ret_pct REAL,
                hit_20d INTEGER,
                tb_outcome TEXT,
                tb_r_multiple REAL,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (ticker, prediction_date)
            );

            -- Dhan & Kite automated daily sell rules & execution audit log
            CREATE TABLE IF NOT EXISTS dhan_auto_sell_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broker TEXT NOT NULL DEFAULT 'DHAN',
                symbol TEXT NOT NULL,
                exchange_segment TEXT NOT NULL DEFAULT 'NSE_EQ',
                qty_mode TEXT NOT NULL DEFAULT 'PERCENT',
                qty_value REAL NOT NULL DEFAULT 100.0,
                limit_price REAL NOT NULL,
                order_timing TEXT NOT NULL DEFAULT 'MARKET_OPEN_DAY',
                priority INTEGER NOT NULL DEFAULT 100,
                enabled INTEGER NOT NULL DEFAULT 1,
                notes TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS dhan_auto_sell_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broker TEXT NOT NULL DEFAULT 'DHAN',
                run_id TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                rule_id INTEGER,
                symbol TEXT NOT NULL,
                exchange_segment TEXT NOT NULL DEFAULT 'NSE_EQ',
                security_id TEXT,
                available_qty REAL,
                remaining_qty REAL,
                calculated_qty INTEGER,
                limit_price REAL,
                order_timing TEXT,
                dry_run INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                dhan_order_id TEXT,
                order_status TEXT,
                message TEXT,
                raw_response_json TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );

            -- ChartDesk (/cview) drawings, price alerts, journal & saved multi-chart layouts
            CREATE TABLE IF NOT EXISTS chart_drawings (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                tool TEXT NOT NULL,
                data_json TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT '#38bdf8',
                label TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS chart_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                condition TEXT NOT NULL,
                target_price REAL NOT NULL,
                note TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                notify_telegram INTEGER NOT NULL DEFAULT 1,
                triggered_price REAL,
                triggered_at TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS chart_journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                entry_price REAL,
                exit_price REAL,
                qty REAL,
                tag TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                trade_date TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS chart_layouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                layout_json TEXT NOT NULL,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            -- Live DhanHQ Footprint / Order Flow bars (bid x ask volume per price bucket)
            CREATE TABLE IF NOT EXISTS footprint_bars (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                bar_time INTEGER NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL DEFAULT 0,
                bid_vol REAL NOT NULL DEFAULT 0,
                ask_vol REAL NOT NULL DEFAULT 0,
                delta REAL NOT NULL DEFAULT 0,
                min_delta REAL NOT NULL DEFAULT 0,
                max_delta REAL NOT NULL DEFAULT 0,
                trade_count INTEGER NOT NULL DEFAULT 0,
                row_size REAL NOT NULL,
                cells_json TEXT NOT NULL DEFAULT '[]',
                source TEXT NOT NULL DEFAULT 'dhan_ws_full',
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (symbol, timeframe, bar_time)
            );

            -- Relational & hot-query indexes
            CREATE INDEX IF NOT EXISTS idx_footprint_bars_sym_tf_time
                ON footprint_bars(symbol, timeframe, bar_time DESC);
            CREATE INDEX IF NOT EXISTS idx_chart_drawings_symbol
                ON chart_drawings(symbol);
            CREATE INDEX IF NOT EXISTS idx_chart_alerts_symbol_active
                ON chart_alerts(symbol, active);
            CREATE INDEX IF NOT EXISTS idx_analysis_history_ticker_created
                ON analysis_history(ticker, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_backtest_trades_backtest_id
                ON backtest_trades(backtest_id);
            CREATE INDEX IF NOT EXISTS idx_backtest_trades_ticker_date
                ON backtest_trades(ticker, trade_date);
            CREATE INDEX IF NOT EXISTS idx_paper_trades_status_dt
                ON paper_trades(status, entry_datetime DESC);
            CREATE INDEX IF NOT EXISTS idx_paper_trades_ticker_status
                ON paper_trades(ticker, status);
            CREATE INDEX IF NOT EXISTS idx_recommender_backtests_run_date
                ON recommender_backtests(run_id, trade_date, ticker);
            CREATE INDEX IF NOT EXISTS idx_shadow_trades_date_signal
                ON shadow_trades(signal_date DESC, signal);
            CREATE INDEX IF NOT EXISTS idx_aquapro_savings_symbol_dt
                ON aquapro_savings_ledger(symbol, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_aquapro_floor_logs_acc_dt
                ON aquapro_floor_logs(account_name, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_auto_scan_alerts_created
                ON auto_scan_alerts(created_at DESC, horizon);
            CREATE INDEX IF NOT EXISTS idx_staged_paper_orders_status
                ON staged_paper_orders(status, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_market_ohlcv_cache_period
                ON market_ohlcv_cache(period, interval, symbol);
            CREATE INDEX IF NOT EXISTS idx_nse_delivery_sym_dt
                ON nse_delivery_cache(symbol, trade_date DESC);
            CREATE INDEX IF NOT EXISTS idx_ft_strategy_status
                ON forward_test_trades(strategy, status, signal_date DESC);
            CREATE INDEX IF NOT EXISTS idx_ft_dedup
                ON forward_test_trades(strategy, ticker, signal_date);
            CREATE INDEX IF NOT EXISTS idx_ai_ops_created
                ON ai_ops_calls(created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_swing_predictions_date_conv
                ON swing_predictions(prediction_date DESC, conviction_tier);
            CREATE INDEX IF NOT EXISTS idx_dhan_auto_sell_rules_sym_prio
                ON dhan_auto_sell_rules(symbol, enabled, priority, id);
            CREATE INDEX IF NOT EXISTS idx_dhan_auto_sell_logs_date_id
                ON dhan_auto_sell_logs(trade_date DESC, id DESC);
        """)
    _migrate_paper_trades_columns()
    _migrate_recommender_backtests_columns()
    _migrate_auto_sell_columns()
    _migrate_plaintext_secrets(norm_path)
    with _DB_STATE_LOCK:
        if norm_path not in _SCHEMA_READY_PATHS:
            _SCHEMA_READY_PATHS.add(norm_path)


@contextmanager
def get_db():
    db_path = os.path.abspath(get_db_path())
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -16000")
    if db_path not in _WAL_INITIALIZED_PATHS:
        with _DB_STATE_LOCK:
            if db_path not in _WAL_INITIALIZED_PATHS:
                try:
                    conn.execute("PRAGMA journal_mode = WAL")
                except sqlite3.Error:
                    pass
                _WAL_INITIALIZED_PATHS.add(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# --- Watchlist ---

def get_watchlist() -> list[dict]:
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM watchlist ORDER BY added_at DESC").fetchall()
        return [dict(r) for r in rows]


def add_to_watchlist(ticker: str, exchange: str = "NSE", name: str | None = None):
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO watchlist (ticker, exchange, name) VALUES (?, ?, ?)",
            (ticker.upper(), exchange, name),
        )


def remove_from_watchlist(ticker: str):
    with get_db() as conn:
        conn.execute("DELETE FROM watchlist WHERE ticker = ?", (ticker.upper(),))


# --- Analysis History ---

def save_analysis(task_id: str, data: dict):
    with get_db() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO analysis_history
            (task_id, ticker, trade_date, signal, market_report, sentiment_report,
             news_report, fundamentals_report, investment_plan, trader_investment_plan,
             final_trade_decision, bull_history, bear_history,
             risk_aggressive_history, risk_conservative_history, risk_neutral_history,
             stats, duration_seconds)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                data.get("ticker"),
                data.get("trade_date"),
                data.get("signal"),
                data.get("market_report"),
                data.get("sentiment_report"),
                data.get("news_report"),
                data.get("fundamentals_report"),
                data.get("investment_plan"),
                data.get("trader_investment_plan"),
                data.get("final_trade_decision"),
                data.get("bull_history"),
                data.get("bear_history"),
                data.get("risk_aggressive_history"),
                data.get("risk_conservative_history"),
                data.get("risk_neutral_history"),
                json.dumps(data.get("stats")) if data.get("stats") else None,
                data.get("duration_seconds"),
            ),
        )


def update_analysis_pnl(task_id: str, entry_price: float, exit_price: float, pnl_amount: float, pnl_pct: float, pnl_status: str):
    with get_db() as conn:
        conn.execute(
            "UPDATE analysis_history SET entry_price=?, exit_price=?, pnl_amount=?, pnl_pct=?, pnl_status=? WHERE task_id=?",
            (entry_price, exit_price, pnl_amount, pnl_pct, pnl_status, task_id),
        )


def get_analysis(task_id: str) -> dict | None:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM analysis_history WHERE task_id = ?", (task_id,)).fetchone()
        if row:
            d = dict(row)
            if d.get("stats"):
                d["stats"] = json.loads(d["stats"])
            return d
        return None


def get_analysis_history(limit: int = 50, offset: int = 0) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            """SELECT task_id, ticker, trade_date, signal, duration_seconds,
                      entry_price, exit_price, pnl_pct, pnl_status, created_at
               FROM analysis_history ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]


# --- Backtest ---

def save_backtest_run(backtest_id: str, data: dict):
    with get_db() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO backtest_runs
            (backtest_id, ticker, initial_capital, position_size_pct, enable_learning,
             total_trades, winning_trades, losing_trades, total_return_pct,
             max_drawdown_pct, final_portfolio_value, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                backtest_id,
                data.get("ticker"),
                data.get("initial_capital"),
                data.get("position_size_pct"),
                data.get("enable_learning"),
                data.get("total_trades", 0),
                data.get("winning_trades", 0),
                data.get("losing_trades", 0),
                data.get("total_return_pct", 0),
                data.get("max_drawdown_pct", 0),
                data.get("final_portfolio_value"),
                data.get("status", "running"),
            ),
        )


def save_backtest_trade(backtest_id: str, trade: dict):
    with get_db() as conn:
        conn.execute(
            """INSERT INTO backtest_trades
            (backtest_id, trade_date, ticker, signal, entry_price, exit_price,
             pnl_amount, pnl_pct, cumulative_pnl, portfolio_value, duration_seconds)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                backtest_id,
                trade.get("trade_date"),
                trade.get("ticker"),
                trade.get("signal"),
                trade.get("entry_price"),
                trade.get("exit_price"),
                trade.get("pnl_amount"),
                trade.get("pnl_pct"),
                trade.get("cumulative_pnl"),
                trade.get("portfolio_value"),
                trade.get("duration_seconds"),
            ),
        )


def get_backtest_run(backtest_id: str) -> dict | None:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM backtest_runs WHERE backtest_id = ?", (backtest_id,)).fetchone()
        return dict(row) if row else None


def get_backtest_trades(backtest_id: str) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM backtest_trades WHERE backtest_id = ? ORDER BY trade_date",
            (backtest_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_backtest_history(limit: int = 20) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM backtest_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# --- Settings ---

def get_setting(key: str) -> str | None:
    db_path = os.path.abspath(get_db_path())
    with get_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return _decrypt_setting(key, row["value"] if row else None, db_path)


def set_setting(key: str, value: str | None):
    db_path = os.path.abspath(get_db_path())
    with get_db() as conn:
        if value is None or value == "":
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            stored = _encrypt_setting(key, str(value), db_path)
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, stored),
            )


def get_all_settings() -> dict:
    db_path = os.path.abspath(get_db_path())
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: _decrypt_setting(r["key"], r["value"], db_path) for r in rows}


# --- Local positions (manual or explicitly synced from Kite) ---

def list_positions(source: str | None = None) -> list[dict]:
    with get_db() as conn:
        if source:
            rows = conn.execute(
                "SELECT * FROM positions WHERE source = ? ORDER BY current_value DESC", (source,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM positions ORDER BY current_value DESC").fetchall()
        return [dict(row) for row in rows]


def get_position(tradingsymbol: str, exchange: str = "NSE") -> dict | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM positions WHERE tradingsymbol = ? AND exchange = ?",
            (tradingsymbol.upper(), exchange.upper()),
        ).fetchone()
        return dict(row) if row else None


def _position_values(data: dict) -> tuple[str, str, tuple]:
    symbol = (data.get("tradingsymbol") or "").strip().upper()
    exchange = (data.get("exchange") or "NSE").strip().upper()
    if not symbol:
        raise ValueError("tradingsymbol is required")
    return symbol, exchange, (
        symbol, exchange, data.get("isin"), data.get("product"),
        data.get("quantity", 0), data.get("t1_quantity", 0),
        data.get("average_price", 0), data.get("last_price"), data.get("close_price"),
        data.get("invested_value"), data.get("current_value"), data.get("pnl"),
        data.get("pnl_pct"), data.get("day_change"), data.get("day_change_pct"),
        data.get("source", "manual"), data.get("notes"),
    )


def _upsert_position_conn(conn: sqlite3.Connection, data: dict):
    _, _, values = _position_values(data)
    conn.execute(
        """INSERT INTO positions
        (tradingsymbol, exchange, isin, product, quantity, t1_quantity,
         average_price, last_price, close_price, invested_value, current_value,
         pnl, pnl_pct, day_change, day_change_pct, source, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(tradingsymbol, exchange) DO UPDATE SET
            isin = COALESCE(excluded.isin, isin),
            product = COALESCE(excluded.product, product),
            quantity = excluded.quantity,
            t1_quantity = excluded.t1_quantity,
            average_price = excluded.average_price,
            last_price = excluded.last_price,
            close_price = excluded.close_price,
            invested_value = excluded.invested_value,
            current_value = excluded.current_value,
            pnl = excluded.pnl,
            pnl_pct = excluded.pnl_pct,
            day_change = excluded.day_change,
            day_change_pct = excluded.day_change_pct,
            source = excluded.source,
            notes = COALESCE(excluded.notes, notes),
            updated_at = datetime('now')""",
        values,
    )


def upsert_position(data: dict):
    """Insert or update one position; callers select the source policy."""
    with get_db() as conn:
        _upsert_position_conn(conn, data)


def replace_kite_positions(rows: list[dict]) -> dict:
    """Apply one explicit Kite snapshot without deleting manual positions.

    Identity includes both symbol and exchange. If a manual row already owns
    the same identity, it is deliberately preserved and the Kite row is
    counted as skipped because this schema has one row per symbol/exchange.
    Kite rows absent from the new snapshot are removed only for identities
    previously sourced from Kite.
    """
    if not isinstance(rows, list):
        raise ValueError("Kite holdings snapshot must be a list")
    incoming: dict[tuple[str, str], dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Kite holdings snapshot contains an invalid row")
        raw_symbol = row.get("tradingsymbol") or row.get("ticker")
        raw_exchange = row.get("exchange") or "NSE"
        if not isinstance(raw_symbol, str) or not isinstance(raw_exchange, str):
            raise ValueError("Kite holdings snapshot contains an invalid symbol or exchange")
        symbol = raw_symbol.strip().upper()
        exchange = raw_exchange.strip().upper()
        if not symbol or not exchange or (symbol, exchange) in incoming:
            raise ValueError("Kite holdings snapshot contains a duplicate or empty identity")
        incoming[(symbol, exchange)] = row

    ensure_db()

    with get_db() as conn:
        manual_keys = {
            (row["tradingsymbol"].upper(), row["exchange"].upper())
            for row in conn.execute("SELECT tradingsymbol, exchange FROM positions WHERE source = 'manual'")
        }
        kite_keys = {
            (row["tradingsymbol"].upper(), row["exchange"].upper())
            for row in conn.execute("SELECT tradingsymbol, exchange FROM positions WHERE source = 'kite'")
        }
        applied_keys = set(incoming) - manual_keys
        for key in applied_keys:
            _upsert_position_conn(conn, {**incoming[key], "source": "kite"})
        stale_keys = kite_keys - applied_keys
        for symbol, exchange in stale_keys:
            conn.execute(
                "DELETE FROM positions WHERE source = 'kite' AND tradingsymbol = ? AND exchange = ?",
                (symbol, exchange),
            )

    return {
        "added": len(applied_keys - kite_keys),
        "updated": len(applied_keys & kite_keys),
        "removed": len(stale_keys),
        "skipped_manual": len(set(incoming) & manual_keys),
        "total": len(incoming),
    }


def delete_position(tradingsymbol: str, exchange: str = "NSE") -> bool:
    with get_db() as conn:
        cursor = conn.execute(
            "DELETE FROM positions WHERE tradingsymbol = ? AND exchange = ?",
            (tradingsymbol.upper(), exchange.upper()),
        )
        return cursor.rowcount > 0


# --- Equity portfolio reviews ---

def save_equity_portfolio_review(review: dict):
    with get_db() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO equity_portfolio_reviews
            (review_id, review_date, holdings_json, summary_json, insights_json,
             model_metadata_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'))""",
            (
                review["review_id"], review["review_date"],
                json.dumps(review.get("holdings", [])),
                json.dumps(review.get("summary", {})),
                json.dumps(review.get("insights", {})),
                json.dumps(review.get("model_metadata", {})),
            ),
        )


def _decode_equity_portfolio_review(row: sqlite3.Row | None) -> dict | None:
    if not row:
        return None
    data = dict(row)
    for column, key, default in (
        ("holdings_json", "holdings", []),
        ("summary_json", "summary", {}),
        ("insights_json", "insights", {}),
        ("model_metadata_json", "model_metadata", {}),
    ):
        raw = data.pop(column, None)
        try:
            data[key] = json.loads(raw) if raw else default
        except (TypeError, ValueError, json.JSONDecodeError):
            data[key] = default
    return data


def get_latest_equity_portfolio_review() -> dict | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM equity_portfolio_reviews ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return _decode_equity_portfolio_review(row)


def get_equity_portfolio_review(review_id: str) -> dict | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM equity_portfolio_reviews WHERE review_id = ?", (review_id,)
        ).fetchone()
        return _decode_equity_portfolio_review(row)


def list_equity_portfolio_reviews(limit: int = 30) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM equity_portfolio_reviews ORDER BY rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
        decoded = [_decode_equity_portfolio_review(row) for row in rows]
        return [d for d in decoded if d is not None]


# --- Paper Trades ---

def add_paper_trade(data: dict) -> int:
    """Open a new paper trade. Returns the new row ID."""
    # Migrate: add columns if missing (safe no-op if they already exist)
    _migrate_paper_trades_columns()

    triggered = data.get("triggered_signals")
    if triggered is not None and not isinstance(triggered, str):
        triggered = json.dumps(triggered)

    # Tag the trade with today's market regime so we can later compute
    # conditional signal performance (some signals only work in BULL, etc.)
    regime_at_entry = data.get("regime_at_entry")
    if regime_at_entry is None:
        try:
            from backend.market_regime import get_current_regime
            regime_at_entry = get_current_regime().get("regime")
        except Exception:
            regime_at_entry = None

    tf = str(data.get("timeframe") or "1d").strip().lower()
    if tf not in ("1d", "2h", "4h"):
        tf = "1d"

    with get_db() as conn:
        qty_val = max(1, int(data.get("quantity") or 1))
        entry_val = float(data.get("entry_price") or 0.0)
        cap_val = data.get("capital_inr")
        if cap_val is None and entry_val > 0:
            cap_val = round(qty_val * entry_val, 2)
        cur_val = data.get("current_price")
        if cur_val is None and entry_val > 0:
            cur_val = round(entry_val, 2)

        cursor = conn.execute(
            """INSERT INTO paper_trades
            (ticker, source, strategy, direction, signal, timeframe, score, confidence,
             success_probability, triggered_signals, entry_price, quantity, capital_inr,
             current_price, stop_loss, target_1, target_2, notes, regime_at_entry)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data.get("ticker"),
                data.get("source", "manual"),
                data.get("strategy"),
                data.get("direction", "LONG"),
                data.get("signal"),
                tf,
                data.get("score"),
                data.get("confidence"),
                data.get("success_probability"),
                triggered,
                entry_val,
                qty_val,
                cap_val,
                cur_val,
                data.get("stop_loss"),
                data.get("target_1"),
                data.get("target_2"),
                data.get("notes"),
                regime_at_entry,
            ),
        )
        return cursor.lastrowid


def _migrate_paper_trades_columns():
    """Add new columns to paper_trades if they don't exist (memoized per DB path)."""
    db_path = os.path.abspath(get_db_path())
    if db_path in _MIGRATED_PAPER_TRADE_PATHS:
        return
    with _DB_STATE_LOCK:
        if db_path in _MIGRATED_PAPER_TRADE_PATHS:
            return
        with get_db() as conn:
            existing = {row["name"] for row in conn.execute("PRAGMA table_info(paper_trades)").fetchall()}
            if not existing:
                return
            for col, ddl in [
                ("strategy", "TEXT"),
                ("confidence", "TEXT"),
                ("triggered_signals", "TEXT"),
                ("regime_at_entry", "TEXT"),  # Market regime when trade was opened
                ("timeframe", "TEXT DEFAULT '1d'"),
                ("quantity", "INTEGER DEFAULT 1"),
                ("capital_inr", "REAL"),
                ("current_price", "REAL"),
                ("close_price", "REAL"),
                ("closed_pnl_pct", "REAL"),
                ("closed_at", "TEXT"),
                ("stop_loss", "REAL"),
                ("target_1", "REAL"),
                ("target_2", "REAL"),
                ("price_15d", "REAL"),
                ("price_30d", "REAL"),
                ("pnl_15d_pct", "REAL"),
                ("pnl_30d_pct", "REAL"),
            ]:
                if col not in existing:
                    try:
                        conn.execute(f"ALTER TABLE paper_trades ADD COLUMN {col} {ddl}")
                    except Exception:
                        pass
            _MIGRATED_PAPER_TRADE_PATHS.add(db_path)


def _migrate_auto_sell_columns():
    """Ensure broker column exists on existing dhan_auto_sell_rules/logs tables."""
    with get_db() as conn:
        for tbl in ("dhan_auto_sell_rules", "dhan_auto_sell_logs"):
            cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            if cols and "broker" not in cols:
                try:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN broker TEXT NOT NULL DEFAULT 'DHAN'")
                except Exception:
                    pass


def list_paper_trades(status: str | None = None) -> list[dict]:
    _migrate_paper_trades_columns()
    with get_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM paper_trades WHERE status = ? ORDER BY entry_datetime DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM paper_trades ORDER BY entry_datetime DESC"
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            if not d.get("timeframe"):
                d["timeframe"] = "1d"
            if d.get("triggered_signals"):
                try:
                    d["triggered_signals"] = json.loads(d["triggered_signals"])
                except Exception:
                    pass
            result.append(d)
        return result


def update_paper_trade_prices(trade_id: int, prices: dict):
    """Update tracked prices + P&L percentages for a paper trade."""
    _migrate_paper_trades_columns()
    with get_db() as conn:
        # Get current trade to calculate P&L
        row = conn.execute("SELECT * FROM paper_trades WHERE id = ?", (trade_id,)).fetchone()
        if not row:
            return
        entry = row["entry_price"]
        direction = row["direction"]
        multiplier = 1 if direction == "LONG" else -1

        def calc_pnl(exit_price):
            if not exit_price or not entry:
                return None
            return round(multiplier * (exit_price - entry) / entry * 100, 2)

        conn.execute(
            """UPDATE paper_trades SET
                price_1d = COALESCE(?, price_1d),
                price_3d = COALESCE(?, price_3d),
                price_5d = COALESCE(?, price_5d),
                price_10d = COALESCE(?, price_10d),
                price_15d = COALESCE(?, price_15d),
                price_30d = COALESCE(?, price_30d),
                pnl_1d_pct = COALESCE(?, pnl_1d_pct),
                pnl_3d_pct = COALESCE(?, pnl_3d_pct),
                pnl_5d_pct = COALESCE(?, pnl_5d_pct),
                pnl_10d_pct = COALESCE(?, pnl_10d_pct),
                pnl_15d_pct = COALESCE(?, pnl_15d_pct),
                pnl_30d_pct = COALESCE(?, pnl_30d_pct),
                updated_at = datetime('now')
               WHERE id = ?""",
            (
                prices.get("price_1d"),
                prices.get("price_3d"),
                prices.get("price_5d"),
                prices.get("price_10d"),
                prices.get("price_15d"),
                prices.get("price_30d"),
                calc_pnl(prices.get("price_1d")),
                calc_pnl(prices.get("price_3d")),
                calc_pnl(prices.get("price_5d")),
                calc_pnl(prices.get("price_10d")),
                calc_pnl(prices.get("price_15d")),
                calc_pnl(prices.get("price_30d")),
                trade_id,
            ),
        )


def update_paper_trade_status(trade_id: int, status: str):
    with get_db() as conn:
        conn.execute(
            "UPDATE paper_trades SET status = ?, updated_at = datetime('now') WHERE id = ?",
            (status, trade_id),
        )


CLOSED_PAPER_STATUSES = (
    "stop_hit",
    "target_hit",
    "time_exit",
    "quarantined",
    "expired",
    "manually_closed",
)


def close_paper_trade_record(
    trade_id: int,
    status: str,
    close_price: float,
    closed_pnl_pct: float,
    note: str | None = None,
) -> None:
    """Persist structured exit status, exit price, realized P&L %, and timestamp."""
    _migrate_paper_trades_columns()
    with get_db() as conn:
        if note:
            conn.execute(
                """UPDATE paper_trades SET
                    status = ?,
                    current_price = ?,
                    close_price = ?,
                    closed_pnl_pct = ?,
                    closed_at = datetime('now'),
                    notes = CASE WHEN COALESCE(notes, '') = '' THEN ? ELSE notes || '\n' || ? END,
                    updated_at = datetime('now')
                   WHERE id = ?""",
                (status, round(float(close_price), 2), round(float(close_price), 2), round(float(closed_pnl_pct), 2), note, note, trade_id),
            )
        else:
            conn.execute(
                """UPDATE paper_trades SET
                    status = ?,
                    current_price = ?,
                    close_price = ?,
                    closed_pnl_pct = ?,
                    closed_at = datetime('now'),
                    updated_at = datetime('now')
                   WHERE id = ?""",
                (status, round(float(close_price), 2), round(float(close_price), 2), round(float(closed_pnl_pct), 2), trade_id),
            )


def delete_paper_trade(trade_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM paper_trades WHERE id = ?", (trade_id,))


def bulk_delete_paper_trades(ids: list[int] | None = None, status: str | None = None) -> int:
    """Delete multiple paper trades by ID list and/or status ('closed', 'expired', 'manually_closed', 'active', 'all')."""
    _migrate_paper_trades_columns()
    with get_db() as conn:
        if ids:
            clean_ids = [int(i) for i in ids if isinstance(i, (int, str)) and str(i).isdigit()]
            if not clean_ids:
                return 0
            ph = ",".join("?" for _ in clean_ids)
            cur = conn.execute(f"DELETE FROM paper_trades WHERE id IN ({ph})", clean_ids)
            return int(cur.rowcount or 0)
        st = (status or "").strip().lower()
        if st == "all":
            cur = conn.execute("DELETE FROM paper_trades")
            return int(cur.rowcount or 0)
        if st == "closed":
            ph = ",".join("?" for _ in CLOSED_PAPER_STATUSES)
            cur = conn.execute(f"DELETE FROM paper_trades WHERE status IN ({ph})", CLOSED_PAPER_STATUSES)
            return int(cur.rowcount or 0)
        if st in ("active",) + CLOSED_PAPER_STATUSES:
            cur = conn.execute("DELETE FROM paper_trades WHERE status = ?", (st,))
            return int(cur.rowcount or 0)
        return 0


def update_paper_trade_current_prices(price_by_id: dict[int, float]) -> None:
    """Batch-update latest cached `current_price` for active paper trades."""
    if not price_by_id:
        return
    _migrate_paper_trades_columns()
    with get_db() as conn:
        conn.executemany(
            "UPDATE paper_trades SET current_price = ?, updated_at = datetime('now') WHERE id = ?",
            [(round(float(px), 2), int(tid)) for tid, px in price_by_id.items()],
        )


# --- Recommender Backtest ---

def _migrate_recommender_backtests_columns():
    """Add 15d/30d horizon and signal calibration columns to recommender_backtests if missing."""
    db_path = os.path.abspath(get_db_path())
    if db_path in _MIGRATED_RECOMMENDER_BT_PATHS:
        return
    with _DB_STATE_LOCK:
        if db_path in _MIGRATED_RECOMMENDER_BT_PATHS:
            return
        with get_db() as conn:
            existing = {row["name"] for row in conn.execute("PRAGMA table_info(recommender_backtests)").fetchall()}
            if not existing:
                return
            for col, ddl in [
                ("return_15d", "REAL"),
                ("return_30d", "REAL"),
                ("outcome_15d", "TEXT"),
                ("outcome_30d", "TEXT"),
                ("triggered_signals", "TEXT"),
                ("regime_at_entry", "TEXT"),
                ("interval", "TEXT DEFAULT '1d'"),
                ("stop_loss", "REAL"),
                ("target_1", "REAL"),
                ("target_2", "REAL"),
                ("trade_outcome", "TEXT"),
                ("bars_to_outcome", "INTEGER"),
                ("max_favorable_pct", "REAL"),
                ("max_adverse_pct", "REAL"),
                ("peak_pct", "REAL"),
                ("peak_bar", "INTEGER"),
                ("trough_pct", "REAL"),
                ("trough_bar", "INTEGER"),
                ("recovery_bar", "INTEGER"),
                ("sl_mode", "TEXT DEFAULT 'atr'"),
                ("sl_source", "TEXT"),
                ("ob_bot", "REAL"),
                ("ob_top", "REAL"),
                ("ob_status", "TEXT"),
                ("ob_quality", "INTEGER"),
            ]:
                if col not in existing:
                    try:
                        conn.execute(f"ALTER TABLE recommender_backtests ADD COLUMN {col} {ddl}")
                    except Exception:
                        pass
            _MIGRATED_RECOMMENDER_BT_PATHS.add(db_path)


def save_recommender_backtest_row(data: dict):
    save_recommender_backtest_rows([data])


def save_recommender_backtest_rows(rows: list[dict]):
    if not rows:
        return
    _migrate_recommender_backtests_columns()

    def _serialize_sigs(val):
        if val is None:
            return None
        if isinstance(val, str):
            return val
        return json.dumps(val)

    params = [
        (
            d.get("run_id"),
            d.get("trade_date"),
            d.get("ticker"),
            d.get("signal"),
            d.get("score"),
            d.get("confidence"),
            d.get("success_probability"),
            d.get("entry_price"),
            d.get("return_1d"),
            d.get("return_3d"),
            d.get("return_5d"),
            d.get("return_10d"),
            d.get("return_15d"),
            d.get("return_30d"),
            d.get("outcome_1d"),
            d.get("outcome_5d"),
            d.get("outcome_15d"),
            d.get("outcome_30d"),
            _serialize_sigs(d.get("triggered_signals")),
            d.get("regime_at_entry"),
            d.get("interval") or "1d",
            d.get("stop_loss"),
            d.get("target_1"),
            d.get("target_2"),
            d.get("trade_outcome"),
            d.get("bars_to_outcome"),
            d.get("max_favorable_pct"),
            d.get("max_adverse_pct"),
            d.get("peak_pct"),
            d.get("peak_bar"),
            d.get("trough_pct"),
            d.get("trough_bar"),
            d.get("recovery_bar"),
            d.get("sl_mode") or "atr",
            d.get("sl_source"),
            d.get("ob_bot"),
            d.get("ob_top"),
            d.get("ob_status"),
            d.get("ob_quality"),
        )
        for d in rows
    ]
    with get_db() as conn:
        conn.executemany(
            """INSERT INTO recommender_backtests
            (run_id, trade_date, ticker, signal, score, confidence, success_probability,
             entry_price, return_1d, return_3d, return_5d, return_10d, return_15d, return_30d,
             outcome_1d, outcome_5d, outcome_15d, outcome_30d, triggered_signals, regime_at_entry,
             interval, stop_loss, target_1, target_2, trade_outcome, bars_to_outcome,
             max_favorable_pct, max_adverse_pct, peak_pct, peak_bar, trough_pct, trough_bar, recovery_bar,
             sl_mode, sl_source, ob_bot, ob_top, ob_status, ob_quality)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            params,
        )


def get_recommender_backtest(run_id: str) -> list[dict]:
    _migrate_recommender_backtests_columns()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM recommender_backtests WHERE run_id = ? ORDER BY trade_date, ticker",
            (run_id,),
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            if d.get("triggered_signals"):
                try:
                    d["triggered_signals"] = json.loads(d["triggered_signals"])
                except Exception:
                    pass
            result.append(d)
        return result


def list_recommender_backtest_runs() -> list[dict]:
    _migrate_recommender_backtests_columns()
    with get_db() as conn:
        rows = conn.execute(
            """SELECT run_id,
                      COALESCE(MAX(interval), '1d') as interval,
                      COALESCE(MAX(sl_mode), 'atr') as sl_mode,
                      MIN(trade_date) as start_date,
                      MAX(trade_date) as end_date,
                      MIN(trade_date) as trade_date,
                      COUNT(*) as signals,
                      SUM(CASE WHEN outcome_5d='win' THEN 1 ELSE 0 END) as wins,
                      SUM(CASE WHEN outcome_5d='loss' THEN 1 ELSE 0 END) as losses,
                      AVG(return_5d) as avg_return_5d,
                      SUM(CASE WHEN outcome_15d='win' THEN 1 ELSE 0 END) as wins_15d,
                      SUM(CASE WHEN outcome_15d='loss' THEN 1 ELSE 0 END) as losses_15d,
                      AVG(return_15d) as avg_return_15d,
                      SUM(CASE WHEN outcome_30d='win' THEN 1 ELSE 0 END) as wins_30d,
                      SUM(CASE WHEN outcome_30d='loss' THEN 1 ELSE 0 END) as losses_30d,
                      AVG(return_30d) as avg_return_30d,
                      SUM(CASE WHEN trade_outcome IN ('T1_HIT', 'T2_HIT') THEN 1 ELSE 0 END) as t1_hits,
                      SUM(CASE WHEN trade_outcome = 'T2_HIT' THEN 1 ELSE 0 END) as t2_hits,
                      SUM(CASE WHEN trade_outcome = 'STOP_HIT' THEN 1 ELSE 0 END) as stop_hits,
                      SUM(CASE WHEN trade_outcome IS NOT NULL THEN 1 ELSE 0 END) as plan_total,
                      MAX(created_at) as created_at
               FROM recommender_backtests
               GROUP BY run_id
               ORDER BY MAX(created_at) DESC"""
        ).fetchall()
        return [dict(r) for r in rows]
