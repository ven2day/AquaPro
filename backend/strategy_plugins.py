"""Dynamic Plugin Loader for user drop-in strategies inside `my_strategies/`."""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd

logger = logging.getLogger("aquapro.strategy_plugins")

DEFAULT_PLUGINS_DIR = Path(__file__).resolve().parent.parent / "my_strategies"

_PLUGIN_LOCK = threading.Lock()
_LOADED_PLUGINS: dict[str, dict[str, Any]] = {}
_PLUGIN_ERRORS: list[dict[str, str]] = []
_PLUGIN_MTIMES: dict[str, float] = {}


def _sanitize_strategy_id(raw_id: str, fallback_stem: str) -> str:
    txt = re.sub(r"[^a-z0-9_]+", "_", (raw_id or fallback_stem).strip().lower()).strip("_")
    if not txt:
        txt = re.sub(r"[^a-z0-9_]+", "_", fallback_stem.lower()).strip("_") or "custom"
    return txt if txt.startswith("custom_") else f"custom_{txt}"


def load_custom_strategies(
    plugins_dir: Optional[Path | str] = None,
    *,
    force_reload: bool = False,
) -> dict[str, Any]:
    """Discover and validate `.py` strategy files from `my_strategies/` (ignoring `_*.py`)."""
    target_dir = Path(plugins_dir) if plugins_dir is not None else DEFAULT_PLUGINS_DIR
    if not target_dir.exists():
        return {"plugins": {}, "errors": [], "directory": str(target_dir)}

    files = sorted(
        p for p in target_dir.glob("*.py")
        if p.is_file() and not p.name.startswith("_")
    )

    with _PLUGIN_LOCK:
        cur_mtimes = {str(p): os.path.getmtime(p) for p in files}
        if not force_reload and plugins_dir is None and cur_mtimes == _PLUGIN_MTIMES and _LOADED_PLUGINS:
            return {
                "plugins": dict(_LOADED_PLUGINS),
                "errors": list(_PLUGIN_ERRORS),
                "directory": str(target_dir),
            }

        loaded: dict[str, dict[str, Any]] = {}
        errors: list[dict[str, str]] = []

        for path in files:
            try:
                spec = importlib.util.spec_from_file_location(f"aquapro_custom_{path.stem}", str(path))
                if spec is None or spec.loader is None:
                    raise ImportError("Unable to load module spec")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)

                meta = getattr(mod, "STRATEGY_META", None)
                gen_fn = getattr(mod, "generate_signal", None)
                if not isinstance(meta, dict) or not callable(gen_fn):
                    raise ValueError("Plugin must define STRATEGY_META dict and generate_signal(ticker, hist)")

                sid = _sanitize_strategy_id(str(meta.get("id") or ""), path.stem)
                name = str(meta.get("name") or path.stem.replace("_", " ").title()).strip()
                style = "intraday" if str(meta.get("style") or "").strip().lower() == "intraday" else "swing"
                hold_days = max(1, min(15, int(meta.get("hold_days") or (1 if style == "intraday" else 5))))

                loaded[sid] = {
                    "id": sid,
                    "name": name,
                    "style": style,
                    "hold_days": hold_days,
                    "file": path.name,
                    "fn": gen_fn,
                }
            except Exception as exc:
                logger.warning("Failed to load custom strategy %s: %s", path.name, exc)
                errors.append({"file": path.name, "error": str(exc)[:200]})

        if plugins_dir is None:
            _LOADED_PLUGINS.clear()
            _LOADED_PLUGINS.update(loaded)
            _PLUGIN_ERRORS.clear()
            _PLUGIN_ERRORS.extend(errors)
            _PLUGIN_MTIMES.clear()
            _PLUGIN_MTIMES.update(cur_mtimes)

        return {"plugins": loaded, "errors": errors, "directory": str(target_dir)}


def get_custom_strategy_metadata(plugins_dir: Optional[Path | str] = None, *, force_reload: bool = False) -> dict[str, Any]:
    res = load_custom_strategies(plugins_dir=plugins_dir, force_reload=force_reload)
    items = [
        {k: v for k, v in p.items() if k != "fn"}
        for p in res["plugins"].values()
    ]
    return {"plugins": items, "errors": res["errors"], "directory": res["directory"]}


def evaluate_custom_strategy(
    plugin: dict[str, Any],
    ticker: str,
    hist: pd.DataFrame,
    sig_date: str,
    entry_price: float,
) -> Optional[dict[str, Any]]:
    """Run a user plugin function with full exception isolation."""
    fn: Optional[Callable[[str, pd.DataFrame], Any]] = plugin.get("fn")
    if not callable(fn):
        return None
    try:
        raw = fn(ticker, hist)
    except Exception as exc:
        logger.debug("Custom strategy %s error on %s: %s", plugin.get("id"), ticker, exc)
        return None

    if not isinstance(raw, dict):
        return None
    direction = str(raw.get("direction") or "").strip().upper()
    if direction not in ("LONG", "SHORT"):
        return None
    strength = raw.get("strength", 2.0)
    try:
        strength_f = float(strength)
    except (TypeError, ValueError):
        strength_f = 2.0

    return {
        "strategy": plugin["id"],
        "ticker": ticker,
        "direction": direction,
        "signal_date": sig_date,
        "entry_price": round(float(raw.get("entry_price") or entry_price), 2),
        "strength": round(strength_f, 2),
        "style": plugin.get("style", "swing"),
        "setup_details": {
            "signal_type": str(raw.get("signal_type") or plugin.get("name") or plugin["id"]),
            "custom_plugin": plugin.get("file"),
            "style": plugin.get("style", "swing"),
        },
    }
