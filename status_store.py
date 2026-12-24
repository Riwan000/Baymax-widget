"""Reads and interprets the status files written by hooks/widget_status.py."""

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

STATUS_DIR = Path(os.environ.get("STATUS_DIR", Path.home() / ".claude" / "widget-status"))
WIDGET_DIR = Path(__file__).resolve().parent
HISTORY_CSV_PATH = WIDGET_DIR / "history.csv"
DEFAULT_NOTIFICATION_THRESHOLD_SECONDS = float(
    os.environ.get("WIDGET_NOTIFY_THRESHOLD_SECONDS", "5.0")
)
STALE_AFTER_SECONDS = 10 * 60
INACTIVE_TIMEOUT_SECONDS = 15 * 60
PRUNE_AFTER_SECONDS = INACTIVE_TIMEOUT_SECONDS

ACTIVE_STATUSES = {"idle", "running", "permission"}
STATUS_RANK = {"permission": 0, "running": 1, "idle": 1}

# Token-pill color tiers. TOKEN_TIER_HIGH doubles as the one-time "large
# context" notification threshold in ui/main_window.py, since that's the
# point a session becomes worth flagging outside the pill color alone.
TOKEN_TIER_WARN = 100_000
TOKEN_TIER_HIGH = 150_000
TOKEN_TIER_CRITICAL = 200_000


@dataclass
class Session:
    session_id: str
    project: str
    cwd: str
    task: str
    status: str
    display_status: str
    started_at: float
    updated_at: float
    alert: str = ""
    alert_full: str = ""          # the whole request, line breaks kept (see widget_status.py)
    # The hook's own word on whether alert_full is only part of the request.
    # None when it didn't say (Antigravity, or a record from an older hook);
    # permission_delivery.is_request_text_cut() decides then.
    alert_cut: object = None
    alert_choices: list = None    # parsed option tokens e.g. ["y","n","always"]
    # Nonce of the pending permission request (Antigravity's gated tools,
    # Claude Code's PermissionRequest hook). A response file must echo it
    # back, so an answer written after the hook timed out can't silently
    # answer the NEXT prompt. Empty on a Claude Code prompt nobody can answer
    # remotely - that one must be answered in the terminal.
    perm_request_id: str = ""

    tokens_in: int = 0
    tokens_out: int = 0
    # Cumulative prompt size across every turn of the session ("context so
    # far"). For Claude/Antigravity hooks this is already the latest turn's
    # size (latest_context_size reads the transcript tail), but OpenCode's
    # session_v2 exposes only running totals, so for those rows this is the
    # multi-million-token sum and context_window below is the comparable one.
    context_tokens: int = 0
    # Size of the most recent turn's prompt - the actual current context
    # window. Mirrors context_tokens for hook rows; OpenCode computes it from
    # the newest assistant message's usage block.
    context_window: int = 0
    shell_pid: int = 0
    current_tool: str = ""
    current_tool_detail: str = ""
    language_icon: str = ""
    model: str = ""
    tool: str = "claude"
    turn_duration: float = 0.0
    turn_started_at: float = 0.0
    prompt: str = ""

    @property
    def has_tokens(self):
        return self.tokens_in > 0 or self.tokens_out > 0

    @property
    def has_context(self):
        return self.context_tokens > 0

    @property
    def has_window(self):
        return self.context_window > 0

    @property
    def has_model(self):
        return bool(self.model)

    @property
    def age_seconds(self):
        return max(0.0, time.time() - self.updated_at)



def _clean_one_line(s: str, limit: int = 160) -> str:
    s = " ".join(s.split())
    if len(s) > limit:
        return s[:limit - 1].rstrip() + "…"
    return s


def simplify_task(prompt: str, task: str = "") -> str:
    """Converts raw prompt/task descriptions into clean, simple human-readable words.
    
    Filters out internal harness boilerplate like Claude Code subagent hand-back disclaimers,
    <task-notification> XML tags, background worker notifications, and raw system messages,
    while preserving actual user prompts and extracting meaningful outcomes.
    """
    text = (prompt or task or "").strip()
    if not text:
        return ""

    # 1. <task-notification> handling
    if "<task-notification>" in text or "<task-id>" in text:
        m_sum = re.search(r"<summary>(.*?)</summary>", text, re.DOTALL | re.IGNORECASE)
        if m_sum and m_sum.group(1).strip():
            return _clean_one_line(m_sum.group(1).strip())
        
        m_res = re.search(r"<result>(.*?)</result>", text, re.DOTALL | re.IGNORECASE)
        if m_res and m_res.group(1).strip():
            clean_res = _clean_one_line(m_res.group(1).strip())
            if len(clean_res) > 10 and not clean_res.startswith("This agent's report was delivered"):
                return clean_res
        
        m_stat = re.search(r"<status>(.*?)</status>", text, re.DOTALL | re.IGNORECASE)
        status_val = m_stat.group(1).strip() if m_stat else "completed"
        return f"Background task {status_val}"

    # 2. <agent-message> & Subagent hand-back handling
    if "<agent-message" in text or "[Subagent hand-back]" in text:
        if "The report follows:" in text:
            after = text.split("The report follows:", 1)[1].strip()
        elif "[Subagent hand-back]" in text:
            parts = re.split(r"\[Subagent hand-back\].*?\n\s*", text, flags=re.DOTALL)
            after = parts[-1].strip() if len(parts) > 1 else text
        else:
            after = re.sub(r"<agent-message[^>]*>", "", text)
            after = re.sub(r"</agent-message>", "", after).strip()

        after = re.sub(r"<[^>]+>", " ", after).strip()
        
        lines = [l.strip() for l in after.splitlines() if l.strip()]
        if lines:
            first_line = lines[0]
            first_line = re.sub(r"^#+\s*", "", first_line)
            first_line = re.sub(r"\*\*([^*]+)\*\*", r"\1", first_line)
            first_line = re.sub(r"`([^`]+)`", r"\1", first_line)
            
            if len(first_line) < 35 and len(lines) > 1:
                second_line = re.sub(r"^#+\s*", "", lines[1])
                second_line = re.sub(r"\*\*([^*]+)\*\*", r"\1", second_line)
                second_line = re.sub(r"`([^`]+)`", r"\1", second_line)
                combined = f"Subagent: {first_line} — {second_line}"
                return _clean_one_line(combined)
            else:
                return _clean_one_line(f"Subagent: {first_line}")
        return "Subagent completed task"

    # 3. Strip any other XML-like tags (e.g. <user-request>, <system-message>, etc.)
    text = re.sub(r"<[^>]+>", " ", text)
    
    # 4. Clean markdown formatting
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    
    return _clean_one_line(text)


def simplify_tool_detail(tool_name: str, detail: str) -> str:
    """Converts technical shell commands or internal tool detail strings into simple words."""
    if not detail:
        return ""
    
    detail = _clean_one_line(detail)

    # 1. Background task watcher / polling
    if "tasks/" in detail and (".output" in detail or "seq " in detail or "grep" in detail):
        return "Waiting for background task"

    # 2. Python inline heredoc / python -c
    if "python" in detail.lower() and ("<<'pyeof'" in detail.lower() or "pyeof" in detail.lower() or "-c " in detail):
        m_file = re.search(r"""[pP]=["']([^"']+\.py)["']""", detail)
        if m_file:
            fname = Path(m_file.group(1)).name
            return f"Running python script ({fname})"
        return "Running inline python script"

    # 3. Simplify pytest
    m_pytest = re.search(r'(?:python(?:\.exe)?\s+(?:-X\s+\S+\s+)?-m\s+)?pytest\s+([^\s;|]+)', detail)
    if m_pytest:
        target = m_pytest.group(1).rstrip()
        return f"Running pytest {target}"

    # 4. Chained shell commands
    if detail.startswith("Running ") or detail.startswith("cd "):
        cmd = detail[8:] if detail.startswith("Running ") else detail
        parts = [p.strip() for p in re.split(r'\s*(?:;|&&)\s*', cmd) if p.strip()]
        if len(parts) > 2:
            first_cmd = parts[0]
            if first_cmd.startswith("cd "):
                first_cmd = parts[1] if len(parts) > 1 else first_cmd
            first_cmd = re.sub(r'\s*\|\s*.*$', '', first_cmd)
            first_cmd = re.sub(r'\s*2>&1.*$', '', first_cmd)
            return _clean_one_line(f"Running {first_cmd} (+ {len(parts)-1} more commands)")

    return detail


_LONE_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def _encodable(fields):
    """The fields with half characters replaced. JSON may carry a lone
    surrogate and json.loads accepts it, but it can't be written as UTF-8: one
    in any session's text made every dashboard response fail, so all sessions
    vanished. Done here because every source of sessions passes through."""
    return {
        key: _LONE_SURROGATE_RE.sub("\ufffd", value) if isinstance(value, str) else value
        for key, value in fields.items()
    }


_file_cache = {}  # str(path) -> ((st_mtime_ns, st_size), parsed_fields_dict)
_FILE_CACHE_MAX = 256
# Two writes in quick succession can leave the same timestamp, and one request id
# is as long as the next, so the size matches too. Cached at once, a new
# permission request stayed hidden behind the one it replaced.
_FILE_SETTLED_NS = 2_000_000_000


def clear_cache():
    _file_cache.clear()


def _load_one(path):
    cache_key = str(path)
    try:
        st = path.stat()
    except OSError:
        _file_cache.pop(cache_key, None)
        return None

    sig = (st.st_mtime_ns, st.st_size)
    cached = _file_cache.get(cache_key)
    if cached is not None and cached[0] == sig:
        fields = cached[1]
    else:
        # Taken before the read: a write during it must count as recent.
        is_settled = time.time_ns() - st.st_mtime_ns > _FILE_SETTLED_NS
        try:
            data = _encodable(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

        session_id = data.get("sessionId")
        updated_at = data.get("updatedAt")
        if not session_id or not isinstance(updated_at, (int, float)):
            return None

        tokens = data.get("tokens") or {}
        raw_prompt = data.get("prompt") or ""
        raw_task = data.get("task", "")
        task_desc = simplify_task(raw_prompt, raw_task)
        tool_detail = data.get("currentToolDetail", "")
        if data.get("status") != "permission":
            # "Running a (+ 2 more commands)" is fine for a call that runs, not
            # for one somebody is about to approve.
            tool_detail = simplify_tool_detail(data.get("currentTool", ""), tool_detail)
        ctx_tokens = int(data.get("contextTokens") or 0)

        fields = {
            "session_id": session_id,
            "project": data.get("project") or "unknown",
            "cwd": data.get("cwd", ""),
            "task": task_desc or raw_task,
            "status": data.get("status", "idle"),
            "started_at": data.get("startedAt", updated_at),
            "updated_at": updated_at,
            "alert": data.get("alert", ""),
            "alert_full": data.get("alertFull", ""),
            "alert_cut": data.get("alertCut"),
            "alert_choices": data.get("alertChoices") or None,
            "perm_request_id": str(data.get("permRequestId") or ""),
            "tokens_in": int(tokens.get("input") or 0),
            "tokens_out": int(tokens.get("output") or 0),
            "context_tokens": ctx_tokens,
            # The hook already reports the current turn's context size, so the
            # cumulative and window figures coincide for these rows.
            "context_window": ctx_tokens,
            "shell_pid": int(data.get("shellPid") or 0),
            "current_tool": data.get("currentTool", ""),
            "current_tool_detail": tool_detail,
            "language_icon": data.get("languageIcon", ""),
            "model": data.get("model") or "",
            "tool": data.get("tool", "claude"),
            "turn_duration": float(data.get("turnDuration") or 0.0),
            "turn_started_at": float(data.get("turnStartedAt") or 0.0),
            "prompt": task_desc or raw_prompt,
        }
        if is_settled:
            if len(_file_cache) >= _FILE_CACHE_MAX:
                _file_cache.clear()
            _file_cache[cache_key] = (sig, fields)

    age = time.time() - fields["updated_at"]
    if age > INACTIVE_TIMEOUT_SECONDS:
        path.unlink(missing_ok=True)
        _file_cache.pop(cache_key, None)
        return None

    status = fields["status"]
    display_status = "stale" if (status == "running" and age > STALE_AFTER_SECONDS) else status
    return Session(display_status=display_status, **fields)


def _opencode_sessions():
    """OpenCode rows, mapped into the same Session shape the hooks produce.

    Imported lazily: status_store is imported by the GUI, and this is the
    only place that needs sqlite access at all."""
    try:
        import opencode_sessions
        rows = opencode_sessions.query_sessions()
    except Exception:
        return []
    sessions = []
    for row in map(_encodable, rows):
        status = "running" if row["running"] else "idle"
        sessions.append(Session(
            session_id=row["session_id"],
            project=row["project"],
            cwd=row["directory"],
            task=row["title"],
            status=status,
            display_status=status,
            started_at=row["created_at"],
            updated_at=row["updated_at"],
            tokens_in=row["tokens_in"],
            tokens_out=row["tokens_out"],
            context_tokens=row["context_tokens"],
            context_window=row.get("context_window", 0),
            current_tool=row["current_tool"],
            current_tool_detail=simplify_tool_detail(
                row["current_tool"], row["current_tool_detail"]
            ),
            model=row["model"],
            tool="opencode",
        ))
    return sessions


TOOL_DISPLAY_NAMES = {
    "claude": "Claude Code",
    "antigravity": "Google Antigravity",
    "opencode": "OpenCode",
}
TOOL_SHORT_NAMES = {
    "claude": "Claude",
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
}


def tool_display_name(tool):
    name = (tool or "claude").lower()
    return TOOL_DISPLAY_NAMES.get(name, name.capitalize())


def tool_short_name(tool):
    name = (tool or "claude").lower()
    return TOOL_SHORT_NAMES.get(name, name.capitalize())


def get_sessions():
    """Returns sessions sorted: active (idle/running/stale) first, then
    finished, each group most-recently-updated first."""
    sessions = []
    if STATUS_DIR.exists():
        for path in STATUS_DIR.glob("*.json"):
            if path.name.startswith("_"):
                continue
            session = _load_one(path)
            if session is not None:
                sessions.append(session)

    sessions.extend(_opencode_sessions())

    def sort_key(session):
        group = 0 if session.status in ACTIVE_STATUSES else 1
        rank = STATUS_RANK.get(session.status, 1)
        return (group, rank, -session.updated_at)

    sessions.sort(key=sort_key)
    return sessions


def clear_finished():
    """Deletes status files for sessions currently marked finished."""
    if not STATUS_DIR.exists():
        return
    for path in STATUS_DIR.glob("*.json"):
        if path.name.startswith("_"):
            continue
        session = _load_one(path)
        if session is not None and session.status == "finished":
            path.unlink(missing_ok=True)


def format_tokens(count):
    if count < 1000:
        return str(count)
    if count < 10_000:
        return f"{count / 1000:.1f}k"
    if count < 1_000_000:
        return f"{round(count / 1000)}k"
    return f"{count / 1_000_000:.1f}M"


def format_tokens_precise(count):
    """One-decimal 'Nk' formatting (e.g. 151300 -> '151.3k'), used for the
    large-context warning notification where format_tokens()'s whole-k
    rounding at this scale would lose the precision the message implies."""
    return f"{count / 1000:.1f}k"


def token_tier(total):
    """Pill color tier for a session's token total: '' (grey, default),
    'warn' (yellow), 'high' (orange), or 'critical' (red)."""
    if total >= TOKEN_TIER_CRITICAL:
        return "critical"
    if total >= TOKEN_TIER_HIGH:
        return "high"
    if total >= TOKEN_TIER_WARN:
        return "warn"
    return ""


MODEL_FAMILIES = ("opus", "sonnet", "haiku", "fable")


def short_model_label(model_id):
    """Turns a raw model id into a short display label for the row pill,
    e.g. 'claude-sonnet-5-20250929' -> 'Sonnet 5', or the older
    'claude-3-5-sonnet-20241022' -> 'Sonnet 3.5', or Gemini models like
    'gemini-3.7-flash' / 'Gemini 3.7 Flash (High)' -> 'Gemini 3.7 Flash'.
    Falls back to the raw id for anything unrecognized rather than showing nothing."""
    if not model_id:
        return ""

    lower = model_id.lower().strip()
    if lower == "auto":
        return "Auto"

    if "gemini" in lower:
        clean = re.sub(r"\(.*?\)", "", model_id).strip()
        parts = [p for p in re.split(r"[-_\s]+", clean) if p]
        res = []
        for p in parts:
            p_lower = p.lower()
            if p_lower == "gemini":
                res.append("Gemini")
            elif p_lower in ("pro", "flash", "ultra", "nano", "lite", "exp"):
                res.append(p.capitalize())
            elif re.match(r"^\d+(\.\d+)?$", p):
                res.append(p)
            else:
                res.append(p.capitalize())
        return " ".join(res)

    tokens = [t for t in re.split(r"[-_]", model_id.lower()) if t != "claude"]
    # A trailing 8-digit token is a release date, not a version number.
    if tokens and re.fullmatch(r"\d{8}", tokens[-1]):
        tokens = tokens[:-1]

    family = next((t for t in tokens if t in MODEL_FAMILIES), None)
    if family is None:
        return model_id

    version = ".".join(t for t in tokens if t != family and t.isdigit())
    return f"{family.capitalize()} {version}" if version else family.capitalize()


def format_relative(seconds):
    seconds = int(seconds)
    if seconds < 5:
        return "just now"
    if seconds < 60:
        return f"{seconds}s ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"
