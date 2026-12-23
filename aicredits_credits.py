"""AICredits wallet, spend, and request tracker for AI Sessions & Rafiq Companion.

AICredits (https://aicredits.in) bills in rupees through a prepaid wallet, so the
OpenRouter equivalent of "/credits" is split in two on their side:

  * an inference key (sk-live-...) can read only GET /v1/credits - the wallet
    balance for that key's account;
  * a management key (akm-...) can read the Management API - wallet, usage
    stats, per-model cost, request log, and transactions.

Spend and request counts are only available with a management key, so that is
what get_credits() prefers. With just an inference key the module still returns
a usable balance (status "partial") instead of failing - the widget should not
go blank just because nobody created a management key yet.

Create one at Dashboard -> Management API (Beta) with scopes wallet:read,
usage:read and transactions:read. Keys are shown once and expire within a year.

Fetches happen in a background thread with in-memory caching so the Qt GUI never
blocks on network I/O - same contract as openrouter_credits.py.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.aicredits.in"
WALLET_PATH = "/api/v1/mgmt/wallet"
USAGE_STATS_PATH = "/api/v1/mgmt/usage/stats"
USAGE_DAILY_PATH = "/api/v1/mgmt/usage/daily"
USAGE_MODELS_PATH = "/api/v1/mgmt/usage/cost-per-model"
USAGE_LOG_PATH = "/api/v1/mgmt/usage"
TRANSACTIONS_PATH = "/api/v1/mgmt/transactions"
INFERENCE_CREDITS_PATH = "/v1/credits"

CONFIG_FILE = Path(__file__).resolve().parent / "companion" / "data" / "config.json"
ENV_MANAGEMENT = "AICREDITS_MANAGEMENT_KEY"
ENV_INFERENCE = "AICREDITS_API_KEY"
CACHE_TTL_SECONDS = 120.0
HTTP_TIMEOUT_SECONDS = 10

# Tier thresholds in INR. Top-ups start at Rs 50, so 50 is the floor where the
# widget should start nagging.
BALANCE_TIER_NORMAL = 200.0
BALANCE_TIER_WARN = 50.0

_cache_lock = threading.Lock()
_cached_result = {
    "balance_inr": None,
    "spend_inr": None,
    "spend_today_inr": None,
    "requests": None,
    "requests_today": None,
    "tokens": None,
    "formatted": "...",
    "tier": "normal",
    "status": "uninitialized",
    "key_kind": None,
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
    """Finds an AICredits key from env, config.json, or a workspace .env file.

    Returns (key, kind) where kind is "management", "inference" or "". The
    management key wins because it is the only one that can read spend.
    """
    pairs = (
        (ENV_MANAGEMENT, "akm-", "management"),
        (ENV_INFERENCE, "sk-live-", "inference"),
        ("AICREDITS_API_KEY", "sk-", "inference"),
    )
    for env_name, prefix, kind in pairs:
        key = os.environ.get(env_name, "").strip()
        if key.startswith(prefix):
            return key, kind

    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
        mgmt = str(cfg.get("aicredits_management_key", "")).strip()
        if mgmt.startswith("akm-"):
            return mgmt, "management"
        inference = str(cfg.get("aicredits_api_key", "")).strip()
        if inference.startswith("sk-"):
            return inference, "inference"

    env_candidate = Path(".env")
    if env_candidate.exists():
        try:
            for line in env_candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
                for env_name, prefix, kind in pairs:
                    if line.startswith(env_name + "="):
                        key = line.split("=", 1)[1].strip().strip("\"' ")
                        if key.startswith(prefix):
                            return key, kind
        except Exception:
            pass

    return "", ""


def save_api_key(key):
    """Persists an AICredits key to companion/data/config.json under the right slot."""
    key = key.strip()
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    cfg["aicredits_management_key" if key.startswith("akm-") else "aicredits_api_key"] = key
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def format_currency(amount):
    """Formats a rupee balance: Rs 1,234.50, Rs 45.00, Rs 0.375 if microscopic."""
    if amount is None:
        return "N/A"
    if amount == 0:
        return "\u20b90.00"
    if abs(amount) < 0.01:
        return f"\u20b9{amount:.3f}"
    return f"\u20b9{amount:,.2f}"


def _num(value):
    """Coerces a value to float, returning None for anything unparseable."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pick(payload, *names):
    """Returns the first present, non-None value among names, including one level
    of nesting under "data"/"stats"/"wallet".

    The Management API is beta and its field spellings were not documented at the
    time this was written (balance_inr is the only confirmed one), so every field
    is read through this instead of payload["..."].
    """
    if not isinstance(payload, dict):
        return None
    for name in names:
        if name in payload and payload[name] is not None:
            return payload[name]
    for wrapper in ("data", "stats", "wallet", "totals", "summary"):
        inner = payload.get(wrapper)
        if isinstance(inner, dict):
            for name in names:
                if name in inner and inner[name] is not None:
                    return inner[name]
    return None


def _rows(payload, *names):
    """Returns the first list found under the given keys, or the payload itself."""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for name in names:
        value = payload.get(name)
        if isinstance(value, list):
            return value
    for wrapper in ("data", "result"):
        inner = payload.get(wrapper)
        if isinstance(inner, dict):
            for name in names:
                value = inner.get(name)
                if isinstance(value, list):
                    return value
    return []


def _request(path, key, params=None):
    """GETs one API path and returns parsed JSON. Raises on HTTP or JSON errors."""
    url = API_BASE + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
        "User-Agent": "ClaudeSessionsWidget/1.0",
    })
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_wallet(key):
    """Wallet balance from the Management API. Returns a dict with balance_inr."""
    if key.startswith("akm-"):
        body = _request(WALLET_PATH, key)
        return {
            "balance_inr": _num(_pick(body, "balance_inr", "balance", "wallet_balance_inr")),
            "low_balance": bool(_pick(body, "low_balance")),
            "max_wallet_balance_inr": _num(_pick(body, "max_wallet_balance_inr")),
        }
    # Inference keys only get a balance, and the exact shape is undocumented, so
    # accept the handful of plausible spellings rather than one guess.
    body = _request(INFERENCE_CREDITS_PATH, key)
    balance = _num(_pick(body, "balance_inr", "balance", "credits", "remaining", "wallet_balance"))
    if balance is None:
        # OpenRouter-style accounts report grant and spend instead of a balance.
        total = _num(_pick(body, "total_credits"))
        used = _num(_pick(body, "total_usage"))
        if total is not None:
            balance = total - (used or 0.0)
    return {"balance_inr": balance, "low_balance": False, "max_wallet_balance_inr": None}


def fetch_usage_stats(key):
    """All-time and today totals: requests, cost, tokens."""
    # The live API answers with flat total_*/ *_today keys, not a nested "today"
    # object; both spellings are accepted because the beta surface may change.
    body = _request(USAGE_STATS_PATH, key)
    today = _pick(body, "today")
    if not isinstance(today, dict):
        today = {}
    return {
        "requests": _num(_pick(body, "total_requests", "requests", "request_count")),
        "cost_inr": _num(_pick(body, "total_cost_inr", "total_cost", "cost_inr", "cost", "spend_inr")),
        "tokens": _num(_pick(body, "total_tokens", "tokens", "token_count")),
        "requests_today": _num(_pick(today, "requests", "total_requests", "request_count"))
                          or _num(_pick(body, "requests_today", "today_requests")),
        "cost_today_inr": _num(_pick(today, "cost_inr", "cost", "spend_inr", "total_cost"))
                          if today else _num(_pick(body, "cost_today", "cost_today_inr", "today_cost")),
        "tokens_today": _num(_pick(today, "tokens", "total_tokens"))
                        or _num(_pick(body, "tokens_today", "today_tokens")),
    }


def fetch_cost_per_model(key):
    """Spend grouped by model, sorted by cost descending."""
    body = _request(USAGE_MODELS_PATH, key)
    models = []
    for row in _rows(body, "model_costs", "models", "cost_per_model", "items"):
        if not isinstance(row, dict):
            continue
        models.append({
            "model": row.get("model") or row.get("requested_model") or "unknown",
            "cost_inr": _num(_pick(row, "cost_inr", "cost", "spend_inr")),
            "requests": _num(_pick(row, "requests", "request_count")),
            "tokens": _num(_pick(row, "tokens", "total_tokens")),
        })
    models.sort(key=lambda m: m["cost_inr"] or 0.0, reverse=True)
    return models


def fetch_daily(key, days=None):
    """Cost per day for the last 30 days (or the days the API returns)."""
    body = _request(USAGE_DAILY_PATH, key)
    rows = []
    for row in _rows(body, "daily_usage", "days", "daily", "usage", "items"):
        if not isinstance(row, dict):
            continue
        rows.append({
            "date": row.get("date") or row.get("day") or "",
            "cost_inr": _num(_pick(row, "cost_inr", "cost", "spend_inr")),
            "requests": _num(_pick(row, "requests", "request_count")),
            "tokens": _num(_pick(row, "tokens", "total_tokens")),
        })
    if days:
        rows = rows[-int(days):]
    return rows


def fetch_requests(key, limit=50, page=1, model=None):
    """Paginated per-request log. Newest first, as the API returns them."""
    body = _request(USAGE_LOG_PATH, key, {"page": page, "limit": limit, "model": model})
    rows = []
    for row in _rows(body, "logs", "requests", "items", "usage"):
        if not isinstance(row, dict):
            continue
        rows.append({
            "id": row.get("id") or row.get("request_id") or "",
            "model": row.get("model") or row.get("requested_model") or "unknown",
            "created_at": row.get("created_at") or row.get("time") or row.get("timestamp"),
            "prompt_tokens": _num(_pick(row, "prompt_tokens")),
            "completion_tokens": _num(_pick(row, "completion_tokens")),
            "total_tokens": _num(_pick(row, "total_tokens")),
            "cost_inr": _num(_pick(row, "cost_inr", "cost")),
            "state": row.get("state") or row.get("status"),
            "wallet_type": row.get("wallet_type"),
        })
    return {
        "requests": rows,
        "total": _num(body.get("total")) if isinstance(body, dict) else None,
        "total_pages": _num(body.get("total_pages")) if isinstance(body, dict) else None,
    }


def fetch_transactions(key, limit=100, page=1):
    """Credit/debit history: top-ups, refunds, charges."""
    body = _request(TRANSACTIONS_PATH, key, {"page": page, "limit": limit})
    rows = []
    for row in _rows(body, "transactions", "items"):
        if not isinstance(row, dict):
            continue
        rows.append({
            "id": row.get("id") or "",
            "amount": _num(row.get("amount")),
            "type": row.get("type") or "",
            "status": row.get("status") or "",
            "description": row.get("description") or "",
            "created_at": row.get("created_at"),
            "invoice_number": row.get("invoice_number"),
        })
    return {
        "transactions": rows,
        "total": _num(body.get("total")) if isinstance(body, dict) else None,
    }


def summarize(key=None, kind=None, include_details=False):
    """One blocking call that builds the cached result dict from the API."""
    if not key:
        key, kind = get_api_key()
    result = {
        "balance_inr": None,
        "spend_inr": None,
        "spend_today_inr": None,
        "requests": None,
        "requests_today": None,
        "tokens": None,
        "formatted": "N/A",
        "tier": "warn",
        "status": "ok",
        "key_kind": kind,
        "error": None,
        "last_updated": time.time(),
    }

    wallet = fetch_wallet(key)
    result["balance_inr"] = wallet.get("balance_inr")
    if result["balance_inr"] is None and key.startswith("sk-"):
        # /v1/credits may answer in OpenRouter's data.total_credits/total_usage
        # shape; if so the balance is derivable even though the key is inference.
        result["balance_inr"] = wallet.get("remaining")

    if kind == "management":
        try:
            stats = fetch_usage_stats(key)
        except Exception as err:
            # Wallet reads can succeed on a key that lacks usage:read; report the
            # balance we already have instead of throwing the whole summary away.
            result["status"] = "partial"
            result["error"] = f"usage: {err}"
        else:
            result["spend_inr"] = stats.get("cost_inr")
            result["spend_today_inr"] = stats.get("cost_today_inr")
            result["requests"] = stats.get("requests")
            result["requests_today"] = stats.get("requests_today")
            result["tokens"] = stats.get("tokens")
    else:
        result["status"] = "partial"
        result["error"] = "Management key (akm-...) needed for spend and requests"

    if include_details and kind == "management":
        result["models"] = fetch_cost_per_model(key)
        result["daily"] = fetch_daily(key)

    balance = result["balance_inr"]
    if balance is None:
        tier = "warn"
    elif balance >= BALANCE_TIER_NORMAL:
        tier = "normal"
    elif balance >= BALANCE_TIER_WARN:
        tier = "warn"
    else:
        tier = "critical"
    result["tier"] = tier
    result["formatted"] = format_currency(balance)
    return result


def _fetch_worker(force):
    global _is_fetching
    key, kind = get_api_key()
    if not key:
        with _cache_lock:
            _cached_result.update({
                "status": "no_key",
                "formatted": "No Key",
                "tier": "warn",
                "error": "No AICredits key found (set AICREDITS_MANAGEMENT_KEY or aicredits_management_key)",
                "last_updated": time.time(),
            })
            _is_fetching = False
            callbacks = list(_listeners)
        for cb in callbacks:
            try:
                cb(dict(_cached_result))
            except Exception:
                pass
        return

    try:
        fresh = summarize(key, kind)
        with _cache_lock:
            _cached_result.update(fresh)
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
    """Returns cached AICredits info immediately, refreshing in a background thread
    when the cache is stale. Mirrors openrouter_credits.get_credits()."""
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
        th = threading.Thread(target=_fetch_worker, args=(force,), daemon=True, name="AICreditsCreditsWorker")
        th.start()

    return result


def _dash(value):
    if value is None:
        return "\u2014"
    if isinstance(value, float):
        value = int(value) if value.is_integer() else value
    return f"{value:,}"


def _local_time(stamp):
    """Renders an ISO timestamp in local time; passes through anything else."""
    if not stamp:
        return "\u2014"
    try:
        dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return str(stamp)


def main(argv=None):
    """CLI: prints wallet balance, spend, request counts and recent history."""
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    if "--help" in argv or "-h" in argv:
        print("usage: python aicredits_credits.py [--json] [--models] [--daily] [--requests N] [--transactions]")
        return 0

    key, kind = get_api_key()
    if not key:
        print("No AICredits key found.")
        print("  Create one: https://aicredits.in/dashboard/api-access (scopes wallet:read usage:read transactions:read)")
        print(f"  Then set {ENV_MANAGEMENT}=akm-... or add aicredits_management_key to companion/data/config.json")
        return 2

    try:
        data = summarize(key, kind)
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", "replace")[:300]
        print(f"HTTP {err.code} from {err.url}: {body}")
        return 1
    except Exception as err:
        print(f"AICredits request failed: {err}")
        return 1

    details = {}
    if kind == "management":
        for flag, fn in (("--models", fetch_cost_per_model), ("--daily", fetch_daily)):
            if flag in argv:
                try:
                    details[flag] = fn(key)
                except Exception as err:
                    details[flag] = str(err)
        if "--requests" in argv:
            idx = argv.index("--requests")
            limit = 20
            if idx + 1 < len(argv) and argv[idx + 1].isdigit():
                limit = int(argv[idx + 1])
            details["--requests"] = fetch_requests(key, limit=limit)
        if "--transactions" in argv:
            details["--transactions"] = fetch_transactions(key)

    if as_json:
        print(json.dumps({"summary": data, "details": details}, indent=2, default=str))
        return 0

    print("AICredits \u2014 account summary")
    print(f"  Key type            {kind}")
    print(f"  Balance             {format_currency(data['balance_inr'])}")
    print(f"  Spend (all time)    {_money(data['spend_inr'])}")
    print(f"  Spend (today)       {_money(data['spend_today_inr'])}")
    print(f"  Requests (all time) {_dash(data['requests'])}")
    print(f"  Requests (today)    {_dash(data['requests_today'])}")
    print(f"  Tokens (all time)   {_dash(data['tokens'])}")
    if data.get("error"):
        print(f"  Note                {data['error']}")

    models = details.get("--models")
    if isinstance(models, list) and models:
        print("\nSpend by model")
        for row in models[:15]:
            reqs = f"{_dash(row['requests']):>7} req  " if row["requests"] is not None else ""
            print(f"  {_money(row['cost_inr']):>12}  {reqs}{row['model']}")
    daily = details.get("--daily")
    if isinstance(daily, list) and daily:
        print("\nSpend by day")
        for row in daily[-14:]:
            reqs = f"  {_dash(row['requests']):>7} req" if row["requests"] is not None else ""
            print(f"  {row['date']:<12} {_money(row['cost_inr']):>12}{reqs}")
    log = details.get("--requests")
    if isinstance(log, dict) and log.get("requests"):
        total = log.get("total")
        shown_total = _dash(total) if total is not None else len(log["requests"])
        print(f"\nRecent requests ({shown_total} total)")
        for row in log["requests"]:
            print(f"  {_local_time(row['created_at']):<16} {_money(row['cost_inr']):>10}  "
                  f"{_dash(row['total_tokens']):>9} tok  {row['model']}")
    txs = details.get("--transactions")
    if isinstance(txs, dict) and txs.get("transactions"):
        print("\nTransactions")
        for row in txs["transactions"]:
            print(f"  {_local_time(row['created_at']):<16} {row['type']:<8} {row['amount']:>10,.2f}  {row['description']}")
    return 0


def _money(amount):
    return "\u2014" if amount is None else format_currency(amount)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
