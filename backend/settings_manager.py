"""Settings manager — handles API keys and LLM provider configuration.

API keys can be set via:
1. Settings UI (stored in SQLite DB) — takes priority
2. .env file (environment variable) — fallback

Keys stored in DB are loaded into os.environ at startup so langchain clients pick them up.
"""

import logging
import os
from backend.db import get_setting, set_setting, get_all_settings

logger = logging.getLogger(__name__)


# Mapping of provider → environment variable name used by langchain clients (Gemini only)
PROVIDER_ENV_KEYS = {
    "google": "GOOGLE_API_KEY",
}

# Provider display info (Gemini only)
PROVIDERS_INFO = {
    "google": {
        "name": "Google Gemini",
        "key_format": "AIza... or AQ....",
        "signup_url": "https://aistudio.google.com/app/apikey",
        "models_deep": [
            "gemini-3.8-flash",
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-3.7-flash",
            "gemini-3.5-flash",
            "gemini-2.5-pro",
        ],
        "models_quick": [
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-3.8-flash",
            "gemma-4-31b-it",
            "gemini-2.5-flash",
        ],
    },
}


def load_api_keys_into_env():
    """Load API keys from DB into os.environ. Call this at startup.

    DB values OVERRIDE env variables (UI takes precedence over .env).
    """
    for provider, env_var in PROVIDER_ENV_KEYS.items():
        db_value = get_setting(f"api_key_{provider}")
        if db_value:
            os.environ[env_var] = db_value
            print(f"[Settings] Loaded API key for {provider} from DB", flush=True)


def save_api_key(provider: str, key: str):
    """Save an API key to DB and update os.environ."""
    set_setting(f"api_key_{provider}", key if key else None)

    env_var = PROVIDER_ENV_KEYS.get(provider)
    if env_var:
        if key:
            os.environ[env_var] = key
        else:
            os.environ.pop(env_var, None)


def get_api_keys_status() -> dict:
    """Return status of all API keys (configured or not, masked value)."""
    result = {}
    for provider, env_var in PROVIDER_ENV_KEYS.items():
        db_value = get_setting(f"api_key_{provider}")
        env_value = os.environ.get(env_var, "")
        active_value = db_value or env_value

        result[provider] = {
            "provider": provider,
            "name": PROVIDERS_INFO.get(provider, {}).get("name", provider),
            "configured": bool(active_value),
            "source": "ui" if db_value else ("env" if env_value else None),
            "masked": _mask_key(active_value) if active_value else None,
            "signup_url": PROVIDERS_INFO.get(provider, {}).get("signup_url"),
            "key_format": PROVIDERS_INFO.get(provider, {}).get("key_format"),
        }
    return result


def _mask_key(key: str) -> str:
    """Mask an API key for display — show only first 7 and last 4 chars."""
    if not key or len(key) < 15:
        return "****"
    return f"{key[:10]}...{key[-4:]}"


def test_api_key(provider: str, key: str | None = None) -> dict:
    """Test if an API key works. Makes a minimal call to verify.

    Args:
        provider: anthropic | openai | google
        key: optional — if provided, tests this key instead of saved one
    """
    # Use provided key or fall back to saved/env
    if key is None:
        env_var = PROVIDER_ENV_KEYS.get(provider)
        db_value = get_setting(f"api_key_{provider}")
        key = db_value or os.environ.get(env_var, "") if env_var else ""

    if not key:
        return {"ok": False, "error": "No API key provided or saved"}

    try:
        if provider == "anthropic":
            from anthropic import Anthropic
            client = Anthropic(api_key=key)
            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=10,
                messages=[{"role": "user", "content": "Say hi"}],
            )
            return {"ok": True, "model": "claude-haiku-4-5-20251001", "message": "API key works!"}

        elif provider == "openai":
            from openai import OpenAI
            client = OpenAI(api_key=key)  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
            resp = client.chat.completions.create(  # type: ignore[attr-defined]  # TODO: fix pre-existing mypy error
                model="gpt-5.4-mini",
                max_tokens=10,
                messages=[{"role": "user", "content": "Say hi"}],
            )
            return {"ok": True, "model": "gpt-5.4-mini", "message": "API key works!"}

        elif provider == "google":
            from google import genai
            client = genai.Client(api_key=key)  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
            cfg = get_llm_config()
            candidates: list[str] = []
            for m in (
                cfg.get("quick_think_llm"),
                "gemini-3.5-flash-lite",
                "gemini-3.8-flash",
                "gemini-3.5-flash",
                "gemini-3.1-flash-lite",
                "gemini-2.5-flash",
            ):
                if m and m not in candidates:
                    candidates.append(m)

            last_exc: Exception | None = None
            for model_name in candidates:
                try:
                    client.models.generate_content(  # type: ignore[attr-defined]  # TODO: fix pre-existing mypy error
                        model=model_name,
                        contents="Say hi",
                    )
                    return {"ok": True, "model": model_name, "message": f"API key verified ({model_name})!"}
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc)
                    # Retry next live model only when the probed model ID is unavailable/not found.
                    if "404" in msg or "NOT_FOUND" in msg:
                        continue
                    logger.exception("API-key provider test failed for %s on %s", provider, model_name)
                    if "401" in msg or "403" in msg or "API_KEY_INVALID" in msg or "PERMISSION_DENIED" in msg:
                        return {"ok": False, "error": "Gemini API key was rejected or lacks permission."}
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                        return {"ok": False, "error": "Gemini quota/rate limit reached for this key."}
                    return {"ok": False, "error": "Provider test failed; check backend logs."}

            logger.error("API-key provider test failed for google (all probed models 404): %s", last_exc)
            return {"ok": False, "error": "No supported Gemini model was accessible for this API key."}

        else:
            return {"ok": False, "error": f"Testing not implemented for {provider}"}

    except Exception:
        logger.exception("API-key provider test failed for %s", provider)
        return {"ok": False, "error": "Provider test failed; check backend logs."}


def get_llm_config() -> dict:
    """Get current LLM provider and model config (Gemini-only)."""
    from tradingagents.default_config import DEFAULT_CONFIG

    saved_provider = (get_setting("llm_provider") or "").strip().lower()
    deep = get_setting("deep_think_llm") or DEFAULT_CONFIG["deep_think_llm"]
    quick = get_setting("quick_think_llm") or DEFAULT_CONFIG["quick_think_llm"]
    if saved_provider and saved_provider != "google":
        deep = DEFAULT_CONFIG["deep_think_llm"]
        quick = DEFAULT_CONFIG["quick_think_llm"]
    if not str(deep).lower().startswith("gemini"):
        deep = DEFAULT_CONFIG["deep_think_llm"]
    if not str(quick).lower().startswith("gemini"):
        quick = DEFAULT_CONFIG["quick_think_llm"]
    return {
        "llm_provider": "google",
        "deep_think_llm": deep,
        "quick_think_llm": quick,
    }


def save_llm_config(provider: str | None = None, deep_model: str | None = None, quick_model: str | None = None):
    """Save LLM provider/model settings to DB."""
    if provider is not None:
        set_setting("llm_provider", provider)
    if deep_model is not None:
        set_setting("deep_think_llm", deep_model)
    if quick_model is not None:
        set_setting("quick_think_llm", quick_model)


def apply_llm_config_to_default():
    """Apply saved LLM config to DEFAULT_CONFIG so it's used by new TradingAgentsGraph instances."""
    from tradingagents.default_config import DEFAULT_CONFIG

    llm = get_llm_config()
    DEFAULT_CONFIG["llm_provider"] = llm["llm_provider"]
    DEFAULT_CONFIG["deep_think_llm"] = llm["deep_think_llm"]
    DEFAULT_CONFIG["quick_think_llm"] = llm["quick_think_llm"]
