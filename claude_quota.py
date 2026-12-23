"""Claude subscription usage limits (5-hour and 7-day windows).

Reads the OAuth token Claude Code keeps in `.credentials.json` and asks
https://api.anthropic.com/api/oauth/usage how much of each rolling window has
been used. Mirrors openrouter_credits.py: a daemon thread does the network I/O,
results sit in a module-level cache under a lock, and get_quota() only ever
returns a copy, so the Qt thread never waits on the network.

The access token is a live credential for the user's whole subscription, so it
is handled more carefully than anything else in the widget:
- it is re-read from disk on every fetch and dropped when the call returns.
  Claude Code refreshes it in place when it expires, and holding our own copy
  would just mean replaying a stale token (and keeping a secret in memory for
  the lifetime of the app) for nothing;
- it never reaches the cache, listeners, log lines or `error` strings. Errors
  are reduced to fixed codes because exception text from urllib/http.client
  can quote request headers (e.g. "Invalid header value b'Bearer ...'");
- it is only sent to api.anthropic.com over verified TLS, and redirects are
  refused: urllib's default redirect handler copies the Authorization header
  onto the new request whatever host it points at.
"""

from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

USAGE_ENDPOINT = "https://api.anthropic.com/api/oauth/usage"
ALLOWED_HOST = "api.anthropic.com"
OAUTH_BETA_HEADER = "oauth-2025-04-20"
USER_AGENT = "ClaudeSessionsWidget/1.0"
REQUEST_TIMEOUT_SECONDS = 5
# The endpoint is rate-limited per account and the numbers move slowly, so a
# 2s UI poll must not turn into a 2s fetch loop.
CACHE_TTL_SECONDS = 300.0
# A 429 means Anthropic is throttling this account's usage checks, not that
# anything is broken. Back off further so the widget doesn't keep poking a
# limit that may take minutes to clear.
RATE_LIMIT_TTL_SECONDS = 900.0
# The real response is a few hundred bytes; the cap only stops a broken proxy
# or captive portal from making us buffer something huge.
MAX_RESPONSE_BYTES = 256 * 1024
# A sane bearer token is a few hundred printable ASCII characters. Anything
# else is a corrupted file, and http.client would reject it with an exception
# whose message contains the token.
MAX_TOKEN_LENGTH = 8192
_TOKEN_PATTERN = re.compile(r"^[\x21-\x7e]+$")

TIER_WARN_PERCENT = 70.0
TIER_CRITICAL_PERCENT = 90.0

# Order matters: it is the display order of `limits`.
LIMIT_LABELS = (
    ("five_hour", "5h"),
    ("seven_day", "7d"),
    ("seven_day_sonnet", "7d Sonnet"),
    ("seven_day_opus", "7d Opus"),
)
FORMATTED_KEYS = ("five_hour", "seven_day")

PLAN_NAMES = {
    "free": "Free",
    "pro": "Pro",
    "max": "Max",
    "team": "Team",
    "enterprise": "Enterprise",
}

# Shown when there are no limits to format. The UI keys off `status`; these
# just keep the badge from being blank.
STATUS_LABELS = {
    "uninitialized": "...",
    "no_credentials": "No login",
    "api_key_mode": "API key",
    "unauthorized": "Auth expired",
    "error": "Unavailable",
    "rate_limited": "rate limited",
    "ok": "-",
}

_cache_lock = threading.Lock()
_cached_result = {
    "status": "uninitialized",
    "plan": None,
    "limits": [],
    "formatted": "...",
    "tier": "normal",
    "error": None,
    "last_updated": 0,
}
_is_fetching = False
_listeners = []
_opener = None


class _QuotaError(Exception):
    """Carries only a status and a fixed code - deliberately no message, so
    nothing derived from the request can ride along into logs or the UI."""

    def __init__(self, status, code, http_status=None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.http_status = http_status


class _RefuseRedirectHandler(urllib.request.HTTPRedirectHandler):
    """The default handler re-sends every header except Content-* to wherever
    the Location points, which would hand the bearer token to any host the
    response names. The usage endpoint never redirects, so a redirect is
    treated as a provider error instead of followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def register_listener(callback):
    """Callback receives a dict copy after every fetch, on the worker thread -
    Qt consumers must marshal to the GUI thread themselves."""
    with _cache_lock:
        if callback not in _listeners:
            _listeners.append(callback)


def unregister_listener(callback):
    with _cache_lock:
        if callback in _listeners:
            _listeners.remove(callback)


def _snapshot_locked():
    """Copies the limit dicts too: a shallow dict() would let a listener
    mutate the cached rows from another thread."""
    return _snapshot_copy(_cached_result)


def _credentials_path():
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    base = Path(config_dir) if config_dir else Path.home() / ".claude"
    return base / ".credentials.json"


def _is_api_key_mode():
    """With an API key or a custom base URL, Claude Code bills per token (or
    talks to another backend), so subscription quota says nothing useful."""
    return bool(
        os.environ.get("ANTHROPIC_API_KEY", "").strip()
        or os.environ.get("ANTHROPIC_BASE_URL", "").strip()
    )


def _map_plan(raw):
    if not isinstance(raw, str):
        return None
    return PLAN_NAMES.get(raw.strip().lower())


def _read_credentials():
    """Returns (token, plan). Opens the file read-only and never writes it:
    Claude Code owns that file and rewrites it on token refresh."""
    path = _credentials_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        raise _QuotaError("no_credentials", "no_credentials")
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict):
        raise _QuotaError("no_credentials", "no_credentials")
    plan = _map_plan(oauth.get("subscriptionType"))
    token = oauth.get("accessToken")
    if not isinstance(token, str):
        raise _QuotaError("no_credentials", "no_credentials")
    token = token.strip()
    if not token or len(token) > MAX_TOKEN_LENGTH or not _TOKEN_PATTERN.match(token):
        raise _QuotaError("no_credentials", "no_credentials")
    return token, plan


def _get_opener():
    """Built lazily (creating the SSL context loads the Windows cert store)
    and without the default redirect handler. create_default_context() keeps
    certificate and hostname verification on."""
    global _opener
    if _opener is None:
        _opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            _RefuseRedirectHandler(),
        )
    return _opener


def _build_request(token):
    """Re-checks the endpoint so an edited constant can't silently start
    sending the token somewhere else or in cleartext."""
    parts = urllib.parse.urlsplit(USAGE_ENDPOINT)
    if parts.scheme != "https" or parts.hostname != ALLOWED_HOST:
        raise _QuotaError("error", "invalid_endpoint")
    return urllib.request.Request(
        USAGE_ENDPOINT,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": OAUTH_BETA_HEADER,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )


def _request_usage(token):
    """Returns the decoded JSON body. Every failure becomes a _QuotaError with
    a fixed code; the original exception is never stored or logged."""
    req = _build_request(token)
    try:
        with _get_opener().open(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as err:
        status = err.code
        err.close()
        if status in (401, 403):
            raise _QuotaError("unauthorized", "unauthorized", status)
        if status == 429:
            raise _QuotaError("rate_limited", "rate_limited", status)
        raise _QuotaError("error", "provider_error", status)
    except (urllib.error.URLError, OSError, ValueError):
        # ValueError: http.client header validation; OSError covers timeouts,
        # socket and TLS errors.
        raise _QuotaError("error", "network")
    except Exception:
        # http.client.HTTPException and anything else unexpected.
        raise _QuotaError("error", "network")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise _QuotaError("error", "invalid_response")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _QuotaError("error", "invalid_response")
    if not isinstance(body, dict):
        raise _QuotaError("error", "invalid_response")
    return body


_FRACTION_PATTERN = re.compile(r"\.(\d+)")


def _parse_reset(value):
    """ISO-8601 -> epoch seconds, or None. Python 3.10's fromisoformat rejects
    a trailing 'Z' and fractions that aren't exactly 3 or 6 digits, both of
    which the API may send, so normalise first."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    text = _FRACTION_PATTERN.sub(lambda m: "." + (m.group(1) + "000000")[:6], text, count=1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _valid_percent(value):
    # bool is an int subclass; True must not read as 1%.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or value < 0.0 or value > 100.0:
        return None
    return value


def _parse_limits(body):
    limits = []
    for key, label in LIMIT_LABELS:
        row = body.get(key)
        if not isinstance(row, dict):
            continue
        percent = _valid_percent(row.get("utilization"))
        if percent is None:
            continue
        limits.append({
            "key": key,
            "label": label,
            "used_percent": percent,
            "resets_at": _parse_reset(row.get("resets_at")),
        })
    if not limits:
        raise _QuotaError("error", "invalid_response")
    return limits


def _format_limits(limits, status):
    by_key = {row["key"]: row for row in limits}
    parts = [
        f"{by_key[key]['label']} {round(by_key[key]['used_percent'])}%"
        for key in FORMATTED_KEYS
        if key in by_key
    ]
    if parts:
        return " · ".join(parts)
    return STATUS_LABELS.get(status, "-")


def _tier_for(limits):
    if not limits:
        return "normal"
    peak = max(row["used_percent"] for row in limits)
    if peak >= TIER_CRITICAL_PERCENT:
        return "critical"
    if peak >= TIER_WARN_PERCENT:
        return "warn"
    return "normal"


def _fetch_update():
    """One fetch, as a cache update. `limits` of None means keep the previous
    good rows: a rate limit or network blip shouldn't blank the badge, and an
    expired token is usually refreshed by Claude Code before the next poll."""
    if _is_api_key_mode():
        return {"status": "api_key_mode", "plan": None, "limits": [], "error": None}
    plan = None
    try:
        token, plan = _read_credentials()
        body = _request_usage(token)
        token = None
        limits = _parse_limits(body)
    except _QuotaError as err:
        token = None
        logger.debug("claude quota fetch failed: %s (http %s)", err.code, err.http_status)
        if err.status == "no_credentials":
            return {"status": "no_credentials", "plan": None, "limits": [], "error": None}
        return {"status": err.status, "plan": plan, "limits": None, "error": err.code}
    except Exception:
        token = None
        logger.debug("claude quota fetch failed: unexpected")
        return {"status": "error", "plan": plan, "limits": None, "error": "unexpected"}
    return {"status": "ok", "plan": plan, "limits": limits, "error": None}


def _refresh_now():
    """Synchronous fetch + cache update + listener fan-out. The worker thread
    calls this; tests call it directly to avoid racing a thread."""
    global _is_fetching
    update = _fetch_update()
    with _cache_lock:
        limits = update["limits"]
        if limits is None:
            limits = _cached_result["limits"]
        _cached_result["status"] = update["status"]
        _cached_result["plan"] = update["plan"]
        _cached_result["limits"] = [dict(row) for row in limits]
        _cached_result["formatted"] = _format_limits(limits, update["status"])
        _cached_result["tier"] = _tier_for(limits)
        _cached_result["error"] = update["error"]
        _cached_result["last_updated"] = time.time()
        _is_fetching = False
        callbacks = list(_listeners)
        snapshot = _snapshot_locked()
    for cb in callbacks:
        try:
            cb(_snapshot_copy(snapshot))
        except Exception:
            logger.debug("claude quota listener raised", exc_info=True)
    return _snapshot_copy(snapshot)


def _snapshot_copy(snapshot):
    result = dict(snapshot)
    result["limits"] = [dict(row) for row in snapshot["limits"]]
    return result


def _fetch_worker():
    global _is_fetching
    try:
        _refresh_now()
    except Exception:
        logger.debug("claude quota worker crashed", exc_info=True)
    finally:
        # Without this an unexpected crash would leave _is_fetching set and
        # the badge would never refresh again for the life of the app.
        with _cache_lock:
            _is_fetching = False


def _start_worker():
    threading.Thread(target=_fetch_worker, daemon=True, name="ClaudeQuotaWorker").start()


def get_quota(force=False):
    """Returns a copy of the cached quota immediately, starting a background
    refresh when the cache is uninitialized, stale, or `force` is set."""
    global _is_fetching
    needs_refresh = False
    with _cache_lock:
        ttl = (
            RATE_LIMIT_TTL_SECONDS
            if _cached_result["status"] == "rate_limited"
            else CACHE_TTL_SECONDS
        )
        stale = (
            force
            or _cached_result["status"] == "uninitialized"
            or time.time() - _cached_result["last_updated"] >= ttl
        )
        if stale and not _is_fetching:
            _is_fetching = True
            needs_refresh = True
        result = _snapshot_locked()
    if needs_refresh:
        try:
            _start_worker()
        except Exception:
            with _cache_lock:
                _is_fetching = False
            logger.debug("claude quota worker failed to start", exc_info=True)
    return result


def format_reset(resets_at, now=None):
    """'resets in 2h 14m' style countdown for a tooltip; '' when unknown."""
    if resets_at is None:
        return ""
    try:
        remaining = float(resets_at) - (time.time() if now is None else float(now))
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(remaining):
        return ""
    if remaining <= 0:
        return "resets now"
    minutes_total = int(remaining // 60)
    if minutes_total < 1:
        return "resets in <1m"
    days, rem_minutes = divmod(minutes_total, 24 * 60)
    hours, minutes = divmod(rem_minutes, 60)
    if days:
        return f"resets in {days}d {hours}h"
    if hours:
        return f"resets in {hours}h {minutes}m"
    return f"resets in {minutes}m"
