"""OpenRouter credits and balance tracker for AI Sessions & Baymax Companion.

Fetches real-time account balance from https://openrouter.ai/api/v1/credits
(total_credits - total_usage) in a non-blocking background thread with in-memory
caching so the Qt GUI and hooks never stutter or block on network I/O.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

CREDITS_ENDPOINT = "https://openrouter.ai/api/v1/credits"
AUTH_KEY_ENDPOINT = "https://openrouter.ai/api/v1/auth/key"
CONFIG_FILE = Path(__file__).resolve().parent / "companion" / "data" / "config.json"
CACHE_TTL_SECONDS = 60.0

# Tier thresholds in USD
BALANCE_TIER_NORMAL = 2.00  # >= $2.00: healthy green
BALANCE_TIER_WARN = 0.50    # >= $0.50 and < $2.00: amber warning
# < $0.50: critical red

_cache_lock = threading.Lock()
_cached_result = {
    "remaining": None,
    "total_credits": None,
    "total_usage": None,
    "formatted": "...",
    "tier": "normal",
    "status": "uninitialized",
    "error": None,
    "last_updated": 0,
}
_is_fetching = False
_listeners = []


def register_listener(callback):
    """Registers a callback function to be notified whenever credits update."""
    with _cache_lock:
        if callback not in _listeners:
            _listeners.append(callback)


def unregister_listener(callback):
    """Removes a previously registered callback."""
    with _cache_lock:
        if callback in _listeners:
            _listeners.remove(callback)


def get_api_key():
    """Finds OpenRouter API key from env, config.json, or local .env files.
    Prefers explicit environment variable, then companion config, then workspace .env."""
    # 1. Environment variable
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key and key.startswith("sk-or-"):
        return key

    # 2. companion/data/config.json
    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            k = cfg.get("openrouter_api_key", "").strip()
            if k and k.startswith("sk-or-"):
                return k
        except Exception:
            pass

    # 3. Check for .env in current workspace
    env_candidate = Path(".env")
    if env_candidate.exists():
        try:
            for line in env_candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("OPENROUTER_API_KEY=") or line.startswith("DEEPSEEK_API_KEY=sk-or-"):
                    parts = line.split("=", 1)
                    if len(parts) == 2:
                        k = parts[1].strip().strip('"\' ')
                        if k.startswith("sk-or-v1-"):
                            return k
        except Exception:
            pass

    return ""


def save_api_key(key):
    """Persists updated OpenRouter key to companion/data/config.json."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    cfg["openrouter_api_key"] = key.strip()
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def format_currency(amount):
    """Formats dollar balance cleanly: $1.02, $0.45, or $0.003 if microscopic."""
    if amount is None:
        return "N/A"
    if amount >= 1.0:
        return f"${amount:.2f}"
    if amount >= 0.01:
        return f"${amount:.2f}"
    if amount > 0.0:
        return f"${amount:.3f}"
    return "$0.00"


def _fetch_from_api(key):
    """Direct HTTP fetch to OpenRouter. Returns dict or raises exception.
    Tries /api/v1/credits first, falling back to /api/v1/auth/key if management key
    privileges are not present."""
    headers = {
        "Authorization": f"Bearer {key}",
        "User-Agent": "ClaudeSessionsWidget/1.0",
    }

    # Attempt account credits endpoint
    try:
        req = urllib.request.Request(CREDITS_ENDPOINT, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            data = body.get("data", {})
            total_credits = float(data.get("total_credits", 0.0))
            total_usage = float(data.get("total_usage", 0.0))
            remaining = max(0.0, total_credits - total_usage)
            return {
                "remaining": remaining,
                "total_credits": total_credits,
                "total_usage": total_usage,
            }
    except urllib.error.HTTPError as err:
        if err.code != 403:
            raise

    # Fallback to key info endpoint
    req = urllib.request.Request(AUTH_KEY_ENDPOINT, headers=headers)
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        data = body.get("data", {})
        limit = data.get("limit")
        usage = float(data.get("usage", 0.0))
        limit_rem = data.get("limit_remaining")
        if limit_rem is not None:
            remaining = float(limit_rem)
        elif limit is not None:
            remaining = max(0.0, float(limit) - usage)
        else:
            remaining = 0.0
        return {
            "remaining": remaining,
            "total_credits": float(limit) if limit else None,
            "total_usage": usage,
        }


def _fetch_worker(force):
    global _is_fetching
    key = get_api_key()
    if not key:
        with _cache_lock:
            _cached_result["status"] = "no_key"
            _cached_result["formatted"] = "No Key"
            _cached_result["tier"] = "warn"
            _cached_result["error"] = "No OpenRouter API key found"
            _cached_result["last_updated"] = time.time()
            _is_fetching = False
            callbacks = list(_listeners)
        for cb in callbacks:
            try:
                cb(dict(_cached_result))
            except Exception:
                pass
        return

    try:
        data = _fetch_from_api(key)
        rem = data["remaining"]
        if rem >= BALANCE_TIER_NORMAL:
            tier = "normal"
        elif rem >= BALANCE_TIER_WARN:
            tier = "warn"
        else:
            tier = "critical"

        with _cache_lock:
            _cached_result["remaining"] = rem
            _cached_result["total_credits"] = data["total_credits"]
            _cached_result["total_usage"] = data["total_usage"]
            _cached_result["formatted"] = format_currency(rem)
            _cached_result["tier"] = tier
            _cached_result["status"] = "ok"
            _cached_result["error"] = None
            _cached_result["last_updated"] = time.time()
            _is_fetching = False
            callbacks = list(_listeners)
    except Exception as err:
        with _cache_lock:
            _cached_result["status"] = "error"
            _cached_result["error"] = str(err)
            _cached_result["last_updated"] = time.time()
            _is_fetching = False
            callbacks = list(_listeners)

    for cb in callbacks:
        try:
            cb(dict(_cached_result))
        except Exception:
            pass


def get_credits(force=False):
    """Returns cached credit info dict immediately. Spawns a background thread
    if the cache is stale or uninitialized, so the GUI thread never blocks."""
    global _is_fetching
    now = time.time()
    needs_refresh = False

    with _cache_lock:
        if force or (_cached_result["status"] == "uninitialized") or (now - _cached_result["last_updated"] > CACHE_TTL_SECONDS):
            if not _is_fetching:
                _is_fetching = True
                needs_refresh = True
        result = dict(_cached_result)

    if needs_refresh:
        th = threading.Thread(target=_fetch_worker, args=(force,), daemon=True, name="OpenRouterCreditsWorker")
        th.start()

    return result
