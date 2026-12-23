"""Google Antigravity plan-quota reader (language server UserStatus RPC).

Ported from engineer-harness/harness_core/antigravity_quota.py (2026-12-21) and
wrapped in the same background-refresh / listener model as claude_quota.py so
the Qt thread never waits on network or disk I/O.

How it works (verified against Antigravity 2.42.0, 2026-12-21):
- Every running Antigravity language server writes a discovery file
  `hub_<httpPort>.json` into `~/.gemini/antigravity/daemon/` containing
  `{pid, httpsPort, httpPort, lsVersion, csrfToken}`.
- The RPC `POST http://127.0.0.1:<httpPort>/exa.language_server_pb.LanguageServerService/GetUserStatus`
  with the header `x-codeium-csrf-token: <csrfToken>` and body `{}` answers with the
  same plan numbers the Antigravity UI shows: plan name, prompt/flow credits, and
  per-model `quotaInfo.remainingFraction` + `resetTime`.
- The csrf token is a local admin credential for that server. It is re-read from the
  discovery file on every fetch, never put in results, logs or error strings, and is
  only ever sent to 127.0.0.1 over the loopback HTTP port the file names. Redirects
  are refused so the header cannot be forwarded anywhere else.

Constraints:
- Stdlib only, importable by a bare system Python.
- Fails soft: no running server, stale discovery files, locked/undersized/oversized
  files and reshaped responses yield a fixed status/error code, never an exception.
- Stale discovery files are expected (one accumulates per server start); candidates
  are tried newest-first and a dead port / wrong token is skipped.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import math
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

USER_STATUS_PATH = "/exa.language_server_pb.LanguageServerService/GetUserStatus"
ALLOWED_HOST = "127.0.0.1"
CSRF_HEADER = "x-codeium-csrf-token"
REQUEST_TIMEOUT_SECONDS = 5.0
CACHE_TTL_SECONDS = 60.0
MAX_DISCOVERY_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_TOKEN_LENGTH = 512

# remainingFraction thresholds (what is left, not what is used)
WARN_REMAINING = 0.30
CRITICAL_REMAINING = 0.10

STATUS_LABELS = {
    "uninitialized": "...",
    "no_server": "no server",
    "unauthorized": "re-auth",
    "error": "Unavailable",
    "ok": "-",
}

_cache_lock = threading.Lock()
_cached = {
    "status": "uninitialized",
    "plan": None,
    "tier": "normal",
    "credits": None,
    "models": [],
    "worst_remaining_fraction": None,
    "next_reset": None,
    "formatted": "...",
    "error": None,
    "last_updated": 0.0,
}
_is_fetching = False
_listeners = []
_opener = None


def _discovery_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "daemon"


def _int(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _valid_token(value) -> bool:
    if not isinstance(value, str) or not value or len(value) > MAX_TOKEN_LENGTH:
        return False
    return all(33 <= ord(ch) < 127 for ch in value)


def _candidate_from(path: Path) -> dict | None:
    """Validated discovery entry, or None. Never raises, never logs the token."""
    try:
        if path.stat().st_size > MAX_DISCOVERY_BYTES:
            return None
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    port = _int(data.get("httpPort"))
    pid = _int(data.get("pid"))
    token = data.get("csrfToken")
    if port is None or not (1 <= port <= 65535):
        return None
    if pid is None or pid <= 0:
        return None
    if not _valid_token(token):
        return None
    version = data.get("lsVersion")
    return {"port": port, "pid": pid, "token": token, "version": version if isinstance(version, str) else None}


def discovery_candidates(directory: Path | None = None) -> list[dict]:
    """Validated discovery entries, newest file first."""
    root = directory if directory is not None else _discovery_dir()
    try:
        files = sorted(root.glob("hub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for path in files:
        entry = _candidate_from(path)
        if entry is not None:
            out.append(entry)
    return out


class _RefuseRedirectHandler(urllib.request.HTTPRedirectHandler):
    """The default handler re-sends the csrf header to wherever Location points."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_opener():
    global _opener
    if _opener is None:
        _opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            _RefuseRedirectHandler(),
        )
    return _opener


def _build_request(port: int, token: str) -> urllib.request.Request:
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError("invalid_port")
    url = f"http://{ALLOWED_HOST}:{port}{USER_STATUS_PATH}"
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or parts.hostname != ALLOWED_HOST or parts.path != USER_STATUS_PATH:
        raise ValueError("invalid_endpoint")
    return urllib.request.Request(
        url,
        data=b"{}",
        method="POST",
        headers={"Content-Type": "application/json", CSRF_HEADER: token},
    )


def _request_usage(port: int, token: str, timeout: float = REQUEST_TIMEOUT_SECONDS):
    """Returns (kind, payload): kind in {'ok','unauthorized','error'}; payload is the
    parsed JSON body, a fixed code string, or None. Error text never escapes: it can
    quote request headers."""
    try:
        req = _build_request(port, token)
    except ValueError as exc:
        return "error", str(exc)
    try:
        resp = _get_opener().open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        code = exc.code
        if code in (401, 403):
            return "unauthorized", f"http_{code}"
        return "error", f"http_{code}"
    except (urllib.error.URLError, OSError, ValueError):
        return "error", "unreachable"
    except Exception:
        return "error", "unreachable"
    try:
        with resp:
            if resp.status != 200:
                return "error", f"http_{resp.status}"
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            return "error", "oversized_response"
        body = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return "error", "invalid_response"
    return "ok", body


def _finite_fraction(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    if not math.isfinite(f) or f < 0.0 or f > 1.0:
        return None
    return f


def _iso_or_none(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _parse_status(body) -> dict:
    """Extracts plan, credits and per-model quota from a UserStatus response."""
    out = {
        "status": "ok",
        "plan": None,
        "tier": "normal",
        "credits": None,
        "models": [],
        "worst_remaining_fraction": None,
        "next_reset": None,
        "error": None,
    }
    if not isinstance(body, dict):
        out.update(status="error", error="invalid_response")
        return out
    user = body.get("userStatus")
    if not isinstance(user, dict):
        out.update(status="error", error="invalid_response")
        return out

    plan_status = user.get("planStatus") if isinstance(user.get("planStatus"), dict) else {}
    plan_info = plan_status.get("planInfo") if isinstance(plan_status.get("planInfo"), dict) else {}
    name = plan_info.get("planName")
    out["plan"] = name if isinstance(name, str) and name else None

    credits = {}
    for key, avail_key, monthly_key in (
        ("prompt", "availablePromptCredits", "monthlyPromptCredits"),
        ("flow", "availableFlowCredits", "monthlyFlowCredits"),
    ):
        monthly = _int(plan_info.get(monthly_key))
        available = _int(plan_status.get(avail_key))
        if monthly is not None or available is not None:
            credits[key] = {"available": available, "monthly": monthly}
    out["credits"] = credits or None

    config_data = user.get("cascadeModelConfigData")
    configs = config_data.get("clientModelConfigs") if isinstance(config_data, dict) else None
    models = []
    worst = None
    next_reset = None
    if isinstance(configs, list):
        for row in configs:
            if not isinstance(row, dict):
                continue
            label = row.get("label")
            if not isinstance(label, str) or not label:
                continue
            model_id = row.get("modelId")
            quota = row.get("quotaInfo") if isinstance(row.get("quotaInfo"), dict) else {}
            fraction = _finite_fraction(quota.get("remainingFraction"))
            if fraction is None:
                continue
            reset = _iso_or_none(quota.get("resetTime"))
            models.append({
                "label": label,
                "model_id": model_id if isinstance(model_id, str) else None,
                "remaining_fraction": fraction,
                "reset_time": reset,
            })
            if worst is None or fraction < worst:
                worst = fraction
            if reset is not None and (next_reset is None or reset < next_reset):
                next_reset = reset
    out["models"] = models
    out["worst_remaining_fraction"] = worst
    out["next_reset"] = next_reset
    if worst is not None:
        if worst <= CRITICAL_REMAINING:
            out["tier"] = "critical"
        elif worst <= WARN_REMAINING:
            out["tier"] = "warn"
    return out


def _snapshot(copy_from: dict) -> dict:
    snap = dict(copy_from)
    snap["models"] = [dict(m) for m in copy_from.get("models", [])]
    if isinstance(copy_from.get("credits"), dict):
        snap["credits"] = {k: dict(v) for k, v in copy_from["credits"].items()}
    else:
        snap["credits"] = None
    return snap


def _format_numbers(data: dict) -> str:
    """Compact header text: used percentage of the tightest model, or the plan."""
    worst = data.get("worst_remaining_fraction")
    if isinstance(worst, (int, float)):
        return f"{round((1.0 - worst) * 100)}% used"
    plan = data.get("plan")
    return str(plan) if plan else "-"


def _format_limits(data: dict) -> str:
    if data.get("models"):
        return _format_numbers(data)
    return STATUS_LABELS.get(data.get("status", "error"), "-")


def _reset_epoch(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    return None


def format_reset(reset_at, now=None) -> str:
    """'resets in 2h 14m' style countdown; accepts ISO-8601 or epoch seconds."""
    epoch = _reset_epoch(reset_at)
    if epoch is None:
        return ""
    try:
        remaining = epoch - (time.time() if now is None else float(now))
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


def _failure(status: str, error: str) -> dict:
    return {
        "status": status,
        "plan": None,
        "tier": "normal",
        "credits": None,
        "models": [],
        "worst_remaining_fraction": None,
        "next_reset": None,
        "error": error,
    }


def _fetch_update(directory: Path | None = None) -> dict:
    """One fetch, as a cache update. Runs network I/O outside the lock."""
    candidates = discovery_candidates(directory)
    if not candidates:
        return _failure("no_server", "no_discovery_file")
    last_error = "unreachable"
    last_status = "error"
    for entry in candidates:
        kind, payload = _request_usage(entry["port"], entry["token"])
        if kind == "ok":
            return _parse_status(payload)
        if kind == "unauthorized":
            last_status, last_error = "unauthorized", payload
        elif payload != "unreachable":
            last_status, last_error = "error", payload
    return _failure(last_status, last_error)


def _refresh_now(directory: Path | None = None) -> dict:
    """Synchronous fetch + cache update + listener fan-out. The worker thread
    calls this; tests call it directly to avoid racing a thread."""
    global _is_fetching
    update = _fetch_update(directory)
    with _cache_lock:
        status = update["status"]
        if status == "no_server":
            merged = dict(update)
        elif status == "ok":
            merged = dict(update)
        else:
            # A failed refresh keeps the last known numbers (stale) instead of
            # blanking the badge, matching claude_quota's error behaviour.
            merged = {
                "status": status,
                "plan": _cached["plan"],
                "tier": _cached["tier"],
                "credits": _cached["credits"],
                "models": _cached["models"],
                "worst_remaining_fraction": _cached["worst_remaining_fraction"],
                "next_reset": _cached["next_reset"],
                "error": update["error"],
            }
        merged["formatted"] = (
            _format_limits(merged) if status != "no_server" else STATUS_LABELS["no_server"]
        )
        _cached.clear()
        _cached.update(merged)
        _cached["last_updated"] = time.time()
        _is_fetching = False
        callbacks = list(_listeners)
        snapshot = _snapshot(_cached)
    for cb in callbacks:
        try:
            cb(_snapshot(snapshot))
        except Exception:
            logger.debug("antigravity quota listener raised", exc_info=True)
    return _snapshot(snapshot)


def _fetch_worker(directory: Path | None = None) -> None:
    global _is_fetching
    try:
        _refresh_now(directory)
    except Exception:
        logger.debug("antigravity quota worker crashed", exc_info=True)
    finally:
        with _cache_lock:
            _is_fetching = False


def _start_worker(directory: Path | None = None) -> None:
    threading.Thread(
        target=_fetch_worker, args=(directory,), daemon=True, name="AntigravityQuotaWorker"
    ).start()


def register_listener(callback):
    """Callback receives a dict copy after every fetch, on the worker thread."""
    with _cache_lock:
        if callback not in _listeners:
            _listeners.append(callback)


def unregister_listener(callback):
    with _cache_lock:
        if callback in _listeners:
            _listeners.remove(callback)


def get_quota(force: bool = False) -> dict:
    """Returns a copy of the cached quota immediately, starting a background
    refresh when the cache is uninitialized, stale, or `force` is set."""
    global _is_fetching
    needs_refresh = False
    with _cache_lock:
        stale = (
            force
            or _cached["status"] == "uninitialized"
            or time.time() - _cached["last_updated"] >= CACHE_TTL_SECONDS
        )
        if stale and not _is_fetching:
            _is_fetching = True
            needs_refresh = True
        result = _snapshot(_cached)
    if needs_refresh:
        try:
            _start_worker()
        except Exception:
            with _cache_lock:
                _is_fetching = False
            logger.debug("antigravity quota worker failed to start", exc_info=True)
    return result


def fetch_quota(force: bool = False, directory: Path | None = None) -> dict:
    """Synchronous snapshot for non-UI callers. Uses the cached result while it
    is fresh, otherwise fetches inline. Never raises."""
    with _cache_lock:
        fresh = (
            not force
            and _cached["status"] != "uninitialized"
            and time.time() - _cached["last_updated"] < CACHE_TTL_SECONDS
        )
        if fresh:
            return _snapshot(_cached)
    return _refresh_now(directory)


def reset_cache() -> None:
    """Test hook: back to the uninitialized state."""
    global _is_fetching
    with _cache_lock:
        _cached.clear()
        _cached.update({
            "status": "uninitialized",
            "plan": None,
            "tier": "normal",
            "credits": None,
            "models": [],
            "worst_remaining_fraction": None,
            "next_reset": None,
            "formatted": "...",
            "error": None,
            "last_updated": 0.0,
        })
        _is_fetching = False
