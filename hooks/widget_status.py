#!/usr/bin/env python
"""Claude Code hook: reports session status to the widget.

Invoked by Claude Code hooks (SessionStart, UserPromptSubmit, PreToolUse,
PermissionRequest, Stop, SessionEnd, Notification, PostToolUse) with the
event name as argv[1] and the hook JSON payload on stdin. Writes one status
file per session to STATUS_DIR so the desktop widget can render live
project/task/status (including a blinking "needs permission" state, the
current tool call, e.g. "Editing app.py", and a one-time-per-session
language icon guess, e.g. 🐍) across every open Claude Code CLI.

Must never raise: any failure here should be invisible to Claude Code, so
everything runs inside a top-level try/except and the process always exits
0. PermissionRequest is the one handler that deliberately blocks - briefly,
and only while the widget is running - so a remote approve/deny can answer
it; every failure there prints nothing, which hands the prompt back to the
normal terminal dialog.
"""

import csv
import ctypes
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import unicodedata
from ctypes import wintypes
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

try:
    # Byte-for-byte copy of engineer-harness/harness_core/agent_usage.py (stdlib-only), shared so
    # token accounting has one implementation. Re-sync with the harness's `sync-usage` command;
    # never edit it here. A missing copy must not break the hook: token fields are just skipped.
    import agent_usage
except Exception:  # pragma: no cover - defensive
    agent_usage = None

STATUS_DIR = Path.home() / ".claude" / "widget-status"
MAX_STDIN_BYTES = 2_000_000
MAX_TASK_CHARS = 200
MAX_ANCESTOR_DEPTH = 12
CONTEXT_TAIL_BYTES = 200_000

TH32CS_SNAPPROCESS = 0x00000002

WIDGET_DIR = Path(__file__).resolve().parent.parent
WIDGET_PYTHONW = WIDGET_DIR / ".venv" / "Scripts" / "pythonw.exe"
WIDGET_APP = WIDGET_DIR / "app.py"
HISTORY_CSV_PATH = WIDGET_DIR / "history.csv"
NO_SPAWN_ENV = "WIDGET_NO_SPAWN"

try:
    if str(WIDGET_DIR) not in sys.path:
        sys.path.insert(0, str(WIDGET_DIR))
    from status_store import simplify_task, simplify_tool_detail
except Exception:
    def simplify_task(prompt, task=""):
        return prompt or task or ""
    def simplify_tool_detail(tool, detail=""):
        return detail or ""



class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_char * 260),
    ]


def _snapshot_processes():
    """Returns {pid: (parent_pid, exe_name_lower)} for every running process,
    via a single Toolhelp32 snapshot (fast, no subprocess spawn)."""
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot in (0, -1):
        return {}

    processes = {}
    entry = _PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32)
    try:
        has_more = kernel32.Process32First(snapshot, ctypes.byref(entry))
        while has_more:
            name = entry.szExeFile.decode("mbcs", errors="ignore").lower()
            processes[entry.th32ProcessID] = (entry.th32ParentProcessID, name)
            has_more = kernel32.Process32Next(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return processes


def find_stable_ancestor_pid(start_pid):
    """The hook's immediate parent is often a short-lived shell wrapper that
    Claude Code spawns just to run the hook command, which exits the moment
    the hook finishes - useless to record for a later click-to-focus action.
    Walks up the real process tree to find the actual claude.exe process,
    which stays alive for the life of the CLI session. Falls back to
    start_pid if claude.exe can't be found in the chain."""
    processes = _snapshot_processes()
    current = start_pid
    for _ in range(MAX_ANCESTOR_DEPTH):
        info = processes.get(current)
        if info is None:
            break
        parent_pid, name = info
        if name == "claude.exe":
            return current
        if not parent_pid or parent_pid == current:
            break
        current = parent_pid
    return start_pid


def sanitize_session_id(raw):
    value = re.sub(r"[^a-zA-Z0-9_-]", "-", raw or "")
    value = re.sub(r"-{2,}", "-", value).strip("-")
    return value or None


def read_payload():
    if sys.stdin.isatty():
        return {}
    # Claude Code writes UTF-8. Read as text, stdin would be decoded with the
    # Windows code page: a request would show as mojibake, or not be readable
    # at all, for as little as one accented letter.
    raw = getattr(sys.stdin, "buffer", None)
    data = raw.read(MAX_STDIN_BYTES).decode("utf-8", "replace") if raw else sys.stdin.read(MAX_STDIN_BYTES)
    if not data.strip():
        return {}
    try:
        return json.loads(data)
    except ValueError:
        return {}


def status_path(session_id):
    return STATUS_DIR / f"{session_id}.json"


def load_existing(path):
    """The session's record, or None if it is missing or unusable. Valid JSON
    that isn't an object (a truncated or hand-edited file) counts as missing
    too: every handler indexes the record like a dict, and raising there
    would - for PermissionRequest - silently turn off remote approval for
    the whole session instead of just starting a fresh record."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


REPLACE_TRIES = 10
REPLACE_RETRY_SECONDS = 0.02


def atomic_write(path, record):
    """Windows refuses to replace a file while anyone has it open, and the widget
    reads these every 2s. Giving up at once lost the update: a Stop that hit such
    a moment left a finished session running for good."""
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    for tries_left in reversed(range(REPLACE_TRIES)):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if not tries_left:
                tmp_path.unlink(missing_ok=True)
                raise
            time.sleep(REPLACE_RETRY_SECONDS)


HISTORY_CSV_HEADERS = [
    "timestamp",
    "project",
    "cli_or_ide",
    "model",
    "duration_seconds",
    "prompt",
    "tokens_in",
    "tokens_out",
    "context_tokens",
]


def append_to_history(record, tool="claude"):
    """Appends a completed turn to HISTORY_CSV_PATH (widget folder / history.csv).
    Safely creates the file and header if not present, and appends
    fields: timestamp, project, cli_or_ide, model, duration_seconds,
    prompt, tokens_in, tokens_out, context_tokens.
    Deduplicated per turn using turnStartedAt so multiple stop events
    don't create duplicate entries."""
    try:
        turn_started = record.get("turnStartedAt")
        if turn_started and record.get("lastLoggedTurn") == turn_started:
            return

        csv_path = getattr(sys.modules.get(__name__), "HISTORY_CSV_PATH", None) or (
            WIDGET_DIR / "history.csv"
        )
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        file_exists = csv_path.exists() and csv_path.stat().st_size > 0
        with open(csv_path, "a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if not file_exists:
                writer.writerow(HISTORY_CSV_HEADERS)

            tokens = record.get("tokens") or {}
            now_iso = datetime.now(timezone.utc).isoformat()
            duration = record.get("turnDuration")
            row = [
                now_iso,
                record.get("project", ""),
                tool,
                record.get("model", ""),
                duration if duration is not None else "",
                record.get("prompt") or record.get("task", ""),
                tokens.get("input", 0),
                tokens.get("output", 0),
                record.get("contextTokens", 0),
            ]
            writer.writerow(row)

        if turn_started:
            record["lastLoggedTurn"] = turn_started
    except Exception:
        pass


def truncate(text, limit=MAX_TASK_CHARS):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


CD_COMMAND_RE = re.compile(r'^cd\s+("[^"]*"|\'[^\']*\'|\S+)(?:\s*&&\s*(.*))?$', re.IGNORECASE)


def _shorten_cd_command(command):
    """Collapse a 'cd <long/absolute/path>' command down to just the target
    folder name, e.g. 'cd "C:/Users/.../widget"' -> 'cd widget/'. Long
    absolute paths otherwise dominate the task line with no useful signal.
    Returns None for commands that aren't a leading cd, so callers can fall
    back to the normal 'Running <command>' rendering."""
    match = CD_COMMAND_RE.match(command)
    if not match:
        return None
    raw_path, rest = match.group(1), match.group(2)
    path = raw_path.strip("\"'")
    folder = Path(path.rstrip("/\\")).name or path
    short = f"cd {folder}/"
    return f"{short} && {rest}" if rest else short


def describe_tool_use(tool_name, tool_input):
    """One human-readable line for what a tool call is about to do, e.g.
    'Reading README.md' or 'Running pytest tests/'. Falls back to a generic
    'Using <ToolName>' for tools not called out below (custom/MCP tools),
    so the widget never shows a blank line for a running tool."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}

    def file_name(key="file_path"):
        path = tool_input.get(key)
        return Path(str(path)).name if path else ""

    if tool_name in ("Read", "NotebookEdit"):
        name = file_name()
        return f"Reading {name}" if name else "Reading a file"
    if tool_name == "Edit":
        name = file_name()
        return f"Editing {name}" if name else "Editing a file"
    if tool_name == "Write":
        name = file_name()
        return f"Writing {name}" if name else "Writing a file"
    if tool_name == "Bash":
        command = str(tool_input.get("command") or "").strip()
        if not command:
            return "Running a command"
        return _shorten_cd_command(command) or f"Running {command}"
    if tool_name == "Grep":
        pattern = tool_input.get("pattern")
        return f"Searching for {pattern}" if pattern else "Searching code"
    if tool_name == "Glob":
        pattern = tool_input.get("pattern")
        return f"Finding {pattern}" if pattern else "Finding files"
    if tool_name == "WebFetch":
        url = tool_input.get("url")
        return f"Fetching {url}" if url else "Fetching a page"
    if tool_name == "WebSearch":
        query = tool_input.get("query")
        return f"Searching {query}" if query else "Searching the web"
    if tool_name == "TodoWrite":
        return "Updating task list"
    if tool_name == "Task":
        description = tool_input.get("description")
        return f"Delegating: {description}" if description else "Delegating to a subagent"
    return f"Using {tool_name}" if tool_name else "Working"


LANGUAGE_MARKERS = (
    ("go.mod", "🐹"),
    ("Cargo.toml", "🦀"),
    ("package.json", "📦"),
    ("pyproject.toml", "🐍"),
    ("requirements.txt", "🐍"),
    ("setup.py", "🐍"),
)


def detect_language_icon(cwd):
    """Best-effort, one-time-per-session language guess from top-level marker
    files in the project directory, so the widget can show e.g. '🐍 widget'
    instead of a plain project name. Never raises; unknown/unreadable
    directories just get no icon."""
    try:
        names = {entry.name for entry in Path(cwd).iterdir()}
    except OSError:
        return ""
    for marker, icon in LANGUAGE_MARKERS:
        if marker in names:
            return icon
    if any(name.endswith(".py") for name in names):
        return "🐍"
    return ""


def transcript_size(transcript_path):
    """Byte offset marking 'end of transcript so far' - used as a checkpoint
    so a later Stop event can sum only the lines written during this turn."""
    if not transcript_path:
        return 0
    try:
        return Path(transcript_path).stat().st_size
    except OSError:
        return 0


def sum_turn_tokens(transcript_path, offset):
    """Sums usage across every assistant message appended to the transcript
    since `offset` (the byte offset recorded at UserPromptSubmit time).

    One API message can span several JSONL lines (e.g. separate entries for
    its thinking block and its tool_use block), each repeating the same
    usage object - so usage is deduplicated by message id, not per line.
    The reading and dedup live in the shared agent_usage module; this keeps
    the widget's fresh-only {input, output} contract (cache excluded)."""
    if agent_usage is None:
        return None
    usage = agent_usage.claude_turn_usage(transcript_path, offset)
    if usage is None:
        return None
    return {"input": usage["input"], "output": usage["output"]}


def _read_transcript_tail_lines(transcript_path):
    """Reads just the tail (bounded by CONTEXT_TAIL_BYTES) of transcript_path
    and returns its non-blank lines, most-recent-first. Shared by
    latest_context_size() and latest_model(), which both only care about the
    single most recent usage-bearing entry and don't need the whole
    transcript."""
    if not transcript_path:
        return []
    try:
        path = Path(transcript_path)
        size = path.stat().st_size
        with open(path, "rb") as handle:
            if size > CONTEXT_TAIL_BYTES:
                handle.seek(size - CONTEXT_TAIL_BYTES)
            content = handle.read().decode("utf-8", errors="ignore")
    except OSError:
        return []
    return [line.strip() for line in reversed(content.splitlines()) if line.strip()]


def latest_context_size(transcript_path):
    """Total context length (input + cache-creation + cache-read tokens) from
    the most recent assistant usage entry in the transcript - the size of
    what gets resent (and billed) on every subsequent turn, unlike
    sum_turn_tokens()'s fresh-only per-turn total."""
    if agent_usage is None:
        return None
    return agent_usage.claude_latest_context(transcript_path, CONTEXT_TAIL_BYTES)


def latest_model(transcript_path):
    """Model id (e.g. 'claude-sonnet-5-20250929') from the most recent
    assistant message in the transcript - the model actually used for the
    last API call, so a mid-session /model switch (or an automatic fallback)
    shows up rather than whatever the session started with."""
    for line in _read_transcript_tail_lines(transcript_path):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        model = message.get("model")
        if model:
            return model
    return None


def load_or_create(session_id, cwd, now, shell_pid):
    """Loads the session's record (or scaffolds a fresh one) and refreshes
    the fields every event keeps current. Returns (path, record)."""
    path = status_path(session_id)
    record = load_existing(path) or {
        "sessionId": session_id,
        "task": "",
        "status": "idle",
        "startedAt": now,
    }
    record["cwd"] = cwd
    record["project"] = Path(cwd).name or cwd
    record["updatedAt"] = now
    record["shellPid"] = shell_pid
    return path, record


def spawn_widget():
    """Launches the widget UI, detached from this hook's process tree so it
    outlives the hook (which Claude Code kills shortly after it returns).
    Safe to call on every SessionStart even if the widget is already
    running: its own single-instance lock (app.py) makes a redundant launch
    a harmless no-op.

    That lock lives under the home folder, so a hook run against a throwaway
    HOME gets a lock of its own and leaves a stray widget (and a second Rafiq)
    on the real desktop. NO_SPAWN_ENV is how such runs opt out."""
    if os.environ.get(NO_SPAWN_ENV):
        return
    # Written by widget_control.turn_off(), when Rafiq is switched off in the Console.
    if (STATUS_DIR / "_off").exists():
        return
    if not WIDGET_PYTHONW.exists() or not WIDGET_APP.exists():
        return
    subprocess.Popen(
        [str(WIDGET_PYTHONW), str(WIDGET_APP)],
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )


def handle_session_start(session_id, cwd, payload, shell_pid):
    path, record = load_or_create(session_id, cwd, time.time(), shell_pid)
    record["pid"] = os.getpid()
    # Sniffed once and cached rather than every poll cycle, since it's a
    # filesystem listdir and the answer can't change during a session.
    if "languageIcon" not in record:
        record["languageIcon"] = detect_language_icon(cwd)
    atomic_write(path, record)
    spawn_widget()


def handle_prompt_submit(session_id, cwd, payload, shell_pid):
    now = time.time()
    path, record = load_or_create(session_id, cwd, now, shell_pid)
    prompt = payload.get("prompt") or payload.get("message") or ""
    record["prompt"] = prompt
    record["task"] = truncate(simplify_task(prompt, prompt))
    record["status"] = "running"
    record["turnStartedAt"] = now
    # A new turn is starting - drop the previous turn's tool line so it
    # doesn't linger over the new task text until the first tool call.
    record["currentTool"] = ""
    record["currentToolDetail"] = ""
    record["transcriptPath"] = payload.get("transcript_path") or record.get("transcriptPath")
    record["transcriptOffset"] = transcript_size(record["transcriptPath"])
    atomic_write(path, record)


def handle_tool_start(session_id, cwd, payload, shell_pid):
    now = time.time()
    path, record = load_or_create(session_id, cwd, now, shell_pid)
    # PreToolUse is async, the PermissionRequest hook for the same call is
    # not - so this event routinely lands while that hook is already waiting
    # for an answer. Flipping the record to running there would hide the
    # prompt from every approval surface mid-wait; the waiting hook cleans
    # up after itself instead.
    if has_live_permission_request(record, now):
        return
    tool_name = payload.get("tool_name") or ""
    record["status"] = "running"
    record["currentTool"] = tool_name
    raw_detail = describe_tool_use(tool_name, payload.get("tool_input"))
    record["currentToolDetail"] = truncate(simplify_tool_detail(tool_name, raw_detail))
    clear_permission_request_fields(record)
    atomic_write(path, record)


def handle_stop(session_id, cwd, payload, shell_pid):
    now = time.time()
    path, record = load_or_create(session_id, cwd, now, shell_pid)
    transcript_path = payload.get("transcript_path") or record.get("transcriptPath")
    # No recorded offset means prompt-submit never ran for this turn (e.g. a
    # resumed session) - summing from 0 would count the entire transcript as
    # one turn, so skip the token field instead.
    tokens = sum_turn_tokens(transcript_path, record.get("transcriptOffset"))
    if tokens is not None:
        record["tokens"] = tokens

    context_tokens = latest_context_size(transcript_path)
    if context_tokens is not None:
        record["contextTokens"] = context_tokens

    model = latest_model(transcript_path)
    if model is not None:
        record["model"] = model

    record["status"] = "finished"
    record["currentTool"] = ""
    record["currentToolDetail"] = ""

    turn_started = record.get("turnStartedAt")
    if turn_started:
        record["turnDuration"] = round(max(0.0, now - turn_started), 2)

    append_to_history(record, tool="claude")
    atomic_write(path, record)


def handle_session_end(session_id, cwd, payload, shell_pid):
    status_path(session_id).unlink(missing_ok=True)


# Matches "[y/n/always/skip]" style bracket option lists in permission prompts.
_BRACKET_CHOICES_RE = re.compile(r"\[([a-zA-Z0-9/,| ]+)\]")
# Matches numbered-list lines like "  1. Yes" or "1) No".
_NUMBERED_CHOICES_RE = re.compile(r"^\s*(\d+)[.)]\s+\S", re.MULTILINE)


def parse_permission_choices(message):
    """Parse selectable option tokens from a Claude Code permission message.

    Tries two patterns in order:
      1. Bracket list  – e.g. "[y/n/always/skip]" → ["y","n","always","skip"]
      2. Numbered list – e.g. "1. Yes\\n2. No"    → ["1","2"]
    Falls back to ["y","n"] when nothing is detected.
    """
    # Pattern 1: bracket list
    for match in _BRACKET_CHOICES_RE.finditer(message):
        # Split on "/" "," "|" or whitespace
        raw = re.split(r"[/,|\s]+", match.group(1).strip())
        choices = [c.strip().lower() for c in raw if c.strip()]
        if choices:
            return choices

    # Pattern 2: numbered list
    numbers = _NUMBERED_CHOICES_RE.findall(message)
    if numbers:
        return numbers

    # Fallback
    return ["y", "n"]


# For Notification messages. PermissionRequest text has MAX_REQUEST_TEXT_CHARS.
MAX_ALERT_FULL_CHARS = 2000


def handle_notification(session_id, cwd, payload, shell_pid):
    message = payload.get("message") or ""
    if "permission" not in message.lower():
        return  # not a permission prompt (e.g. idle-input nudge) - ignore

    path, record = load_or_create(session_id, cwd, time.time(), shell_pid)
    # The permission_prompt notification for a tool call is the same prompt
    # PermissionRequest already recorded, with a vaguer message ("Claude
    # needs your permission to use Bash") - and it can land while that hook
    # is still waiting. Rewriting the record here would duplicate the alert
    # (new updatedAt) and, worse, could wipe the request id mid-wait.
    if (
        record.get("status") == "permission"
        and record.get("alertSource") == ALERT_SOURCE_PERMISSION_REQUEST
    ):
        return
    record["status"] = "permission"
    record["alert"] = truncate(message)
    # Full message (up to 2000 chars) for the popup dialog
    full = " ".join(str(message).split())
    record["alertFull"] = full[:MAX_ALERT_FULL_CHARS]
    record["alertCut"] = len(full) > MAX_ALERT_FULL_CHARS
    # Parsed choice tokens for rendering buttons
    record["alertChoices"] = parse_permission_choices(message)
    atomic_write(path, record)


def handle_tool_complete(session_id, cwd, payload, shell_pid):
    """Clears a permission alert once a tool actually runs (proof it was
    approved). Only touches records currently in the permission state:
    Stop and PostToolUse hooks are both async, so an unconditional write
    here could land after Stop and flip a finished session back to running."""
    path = status_path(session_id)
    record = load_existing(path)
    if record is None or record.get("status") != "permission":
        return
    now = time.time()
    # A late PostToolUse for an EARLIER tool can land while a PermissionRequest
    # hook is waiting on the next one; only this call's own completion (same
    # tool name + input) proves the pending prompt was answered.
    if has_live_permission_request(record, now) and record.get("permToolKey") != permission_tool_key(
        payload.get("tool_name"), payload.get("tool_input")
    ):
        return
    record["status"] = "running"
    record["alert"] = ""
    record["alertFull"] = ""
    record.pop("alertCut", None)
    record["alertChoices"] = []
    clear_permission_request_fields(record)
    record["updatedAt"] = now
    record["shellPid"] = shell_pid
    atomic_write(path, record)


# --- PermissionRequest: remote approve/deny without typing into a terminal ---
#
# Approvals used to be delivered by focusing the terminal and typing the
# answer with SendKeys. Whatever has keyboard focus gets those keys, and on
# Windows that is not knowable in advance: a different tab of the same Windows
# Terminal window, or another window of a multi-window app like VS Code, looks
# exactly like the right target. PermissionRequest answers the prompt through
# Claude Code itself: the hook writes the prompt with a random request id,
# polls for _perm_response_<session>_<id>.json (written by
# permission_delivery.py), and returns the decision as JSON. Anything short of
# a valid answer prints nothing, and Claude Code falls back to its normal
# terminal prompt - the hook never allows on error.

ALERT_SOURCE_PERMISSION_REQUEST = "permission-request"
PERMISSION_WAIT_ENV = "WIDGET_PERMISSION_WAIT_SECONDS"
# Short on purpose. The Claude Code docs don't say whether the terminal
# dialog is drawn while this hook runs ("runs when Claude Code is about to
# ask you for permission"), so the safe reading is that it isn't: anyone at
# the keyboard is staring at a frozen prompt until we return. 20s is enough
# to notice the blinking row / Telegram card and tap once, short enough that
# answering at the terminal instead costs little.
DEFAULT_PERMISSION_WAIT_SECONDS = 20.0
# install.py registers this hook with a 120s timeout; staying below it means
# Claude Code never kills us mid-wait (a killed hook skips the cleanup).
MAX_PERMISSION_WAIT_SECONDS = 110.0
PERMISSION_POLL_INTERVAL = 0.1
# Re-checking the record and the widget's pid every poll would be wasteful;
# once a second is plenty to notice "nobody can answer this any more".
PERMISSION_RECHECK_EVERY_POLLS = 10
# How long after its deadline a request still counts as live for the
# tool-start / tool-complete guards - covers a hook process that was killed
# before it could clean up, without pinning the record forever.
PERMISSION_EXPIRY_GRACE_SECONDS = 5.0
PERMISSION_STALE_RESPONSE_SECONDS = 2 * MAX_PERMISSION_WAIT_SECONDS
PERMISSION_DENY_MESSAGE = "Denied from the Claude Sessions widget."
PERMISSION_DECISIONS = ("allow", "always", "deny")
WIDGET_LOCK_NAME = "_widget.lock"

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
_LOCK_PID_RE = re.compile(r"^[0-9]{1,10}\Z")


def has_live_permission_request(record, now):
    try:
        expires_at = float(record.get("permExpiresAt") or 0)
    except (TypeError, ValueError):
        return False
    return bool(
        record.get("status") == "permission"
        and record.get("permRequestId")
        and now < expires_at
    )


def clear_permission_request_fields(record):
    for key in ("permRequestId", "permExpiresAt", "permToolKey", "alertSource"):
        record.pop(key, None)


def permission_tool_key(tool_name, tool_input):
    """Identifies one tool call across hook events (PermissionRequest has no
    tool_use_id), so PostToolUse can tell 'the call we asked about ran' from
    'an earlier call finished late'."""
    try:
        raw = json.dumps([tool_name or "", tool_input], sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(tool_name or "")
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]


def permission_wait_seconds():
    raw = os.environ.get(PERMISSION_WAIT_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_PERMISSION_WAIT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_PERMISSION_WAIT_SECONDS
    if value != value:  # NaN
        return DEFAULT_PERMISSION_WAIT_SECONDS
    return max(0.0, min(value, MAX_PERMISSION_WAIT_SECONDS))


def _is_live_python_process(pid):
    """True if pid is a running python(w).exe. The lock file outlives a crash
    and pids get reused, so 'some process has this pid' isn't enough - but a
    false positive only costs a wait that times out into the terminal prompt."""
    # A private WinDLL instance so setting restype/argtypes can't leak into
    # ctypes.windll.kernel32, which the process walk above shares.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        if exit_code.value != STILL_ACTIVE:
            return False
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return False
        return Path(buffer.value).name.lower().startswith("python")
    finally:
        kernel32.CloseHandle(handle)


def widget_is_running():
    """Whether anything can answer a remote approval. app.py holds _widget.lock
    (a QLockFile: first line is the owner's pid) for as long as it runs, and
    it hosts every approval surface - popup, dashboard, Telegram.
    Without it, waiting would only delay the terminal prompt for nothing."""
    try:
        text = (STATUS_DIR / WIDGET_LOCK_NAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    lines = text.splitlines()
    pid_text = lines[0].strip() if lines else ""
    if not _LOCK_PID_RE.match(pid_text):
        return False
    try:
        return _is_live_python_process(int(pid_text))
    except Exception:
        return False


# Where an "Always" grant may be written (docs: "Permission update entries").
# "session" is in-memory and dies with the session; "localSettings" is
# .claude/settings.local.json - the personal, per-project file the terminal's
# own "don't ask again" suggestions target. Deliberately NOT projectSettings
# (.claude/settings.json is usually committed, so a remote click would grant
# the rule to everyone who clones the repo) and NOT userSettings
# (~/.claude/settings.json applies to every project on the machine). An
# entry asking for either is dropped, not downgraded: rewriting where a rule
# lands would be granting something the user never saw offered.
SAFE_PERMISSION_DESTINATIONS = ("session", "localSettings")
MAX_SUGGESTION_STRING_CHARS = 4096


def _bounded_str(value):
    return isinstance(value, str) and 0 < len(value) <= MAX_SUGGESTION_STRING_CHARS


def _rebuild_rule(rule):
    if not isinstance(rule, dict) or not _bounded_str(rule.get("toolName")):
        return None
    rebuilt = {"toolName": rule["toolName"]}
    if "ruleContent" in rule:
        if not _bounded_str(rule["ruleContent"]):
            return None
        rebuilt["ruleContent"] = rule["ruleContent"]
    return rebuilt


def _rebuild_suggestion(entry):
    """A fresh entry holding only the documented keys for its type, each type
    checked - or None. Copying the entry would forward any extra key Claude
    Code (or a future version) put in it, e.g. a stray "mode" inside an
    addRules entry; nothing unknown is ever echoed back."""
    if not isinstance(entry, dict):
        return None
    destination = entry.get("destination")
    if destination not in SAFE_PERMISSION_DESTINATIONS:
        return None
    kind = entry.get("type")
    if kind == "addRules":
        rules = entry.get("rules")
        if entry.get("behavior") != "allow" or not isinstance(rules, list) or not rules:
            return None
        rebuilt_rules = [_rebuild_rule(rule) for rule in rules]
        if any(rule is None for rule in rebuilt_rules):
            return None
        return {"type": "addRules", "rules": rebuilt_rules, "behavior": "allow", "destination": destination}
    if kind == "addDirectories":
        directories = entry.get("directories")
        if not isinstance(directories, list) or not directories:
            return None
        if not all(_bounded_str(d) for d in directories):
            return None
        return {"type": "addDirectories", "directories": list(directories), "destination": destination}
    if kind == "setMode" and entry.get("mode") == "acceptEdits":
        return {"type": "setMode", "mode": "acceptEdits", "destination": destination}
    return None


def safe_permission_suggestions(suggestions):
    """The subset of Claude Code's own permission_suggestions that "Always"
    may echo back as updatedPermissions. Only grants the terminal dialog
    itself offers for "don't ask again" - allow rules, extra working
    directories, accept-edits mode - each rebuilt from known keys. Never a
    mode change to bypassPermissions, never deny/remove/replace rules. These
    come from the hook's stdin, never from the response file, so the widget
    side can't inject a rule."""
    if not isinstance(suggestions, list):
        return []
    safe = []
    for entry in suggestions:
        rebuilt = _rebuild_suggestion(entry)
        if rebuilt is not None:
            safe.append(rebuilt)
    return safe


# --- The text a person approves ---
#
# It used to be one line: the command with its line breaks collapsed, or just
# the path. "echo hi # tidy up" + newline + "rm -rf ~/x" then read as one
# harmless comment, and an edit never showed what it wrote. Now every input
# field is shown, as
#
#     Bash
#     【⚠ SANDBOX OFF · dangerouslyDisableSandbox】 true
#     【command · 2 lines】
#     │ echo hi # tidy up
#     │ rm -rf ~/x
#     【description】 Tidy up
#
# The agent writes the values, so they must not be able to pass for a label.
# A marker of ordinary characters ("description:") could be typed into a
# command, and the bar alone isn't enough because a long line wraps to the
# left edge. So 【 and 】 are ours only: in a value they, and brackets that look
# like them, are spelled out as ⟨U+3010⟩, just like characters that draw
# nothing, reorder the text around them, or paint over it.

# Two or three screens of a popup is already more than anyone reads within the
# wait; this is far above that, and still keeps the status file, which is
# re-read by every surface, small.
MAX_REQUEST_TEXT_CHARS = 16_000
CUT_NOTICE = "⚠ CUT · only part of this request is here"
# Room for a cut field's marker, plus enough of its text to recognise it.
MIN_CUT_FIELD_CHARS = 220
MAX_FIELD_NAME_CHARS = 120
MAX_REQUEST_FIELDS = 500
# Deeper values are shown as JSON; a label naming more steps is unreadable.
MAX_FIELD_DEPTH = 6

# What the call acts on comes first. Long content comes after the short
# switches that change what the call does, and "description" last: it is the
# agent's own account of the call, not part of what will run.
MAIN_FIELDS = ("command", "file_path", "notebook_path", "path", "url", "pattern", "query")
CONTENT_FIELDS = ("content", "old_string", "new_string", "new_source", "edits")
RANK_DANGER, RANK_MAIN, RANK_SWITCH, RANK_OTHER, RANK_CONTENT, RANK_DESCRIPTION = range(6)

# \Z, because $ also matches before a final line break.
_PLAIN_FIELD_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")
# isprintable() misses these: they count as letters or marks but draw nothing.
_INVISIBLE_CODES = frozenset([
    0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, 0xFFFC,
    *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0),
])


OVERLAY_CLASS = 1  # Unicode combining class of marks drawn through a letter


def _is_like_our_brackets(char):
    # By name, so the vertical and tortoise-shell forms can't be forgotten.
    # Japanese and Chinese quotes (「」『』《》) look different and are common.
    if char.isascii() or unicodedata.category(char) not in ("Ps", "Pe"):
        return False
    name = unicodedata.name(char, "")
    # LENTICULAR too: the official name of U+FE18 misspells "bracket".
    return ("BRACKET" in name or "LENTICULAR" in name) and "CORNER" not in name and char not in "《》"


def _hides_text(char):
    """Whether a character must be spelled out wherever it stands."""
    return (
        not char.isprintable()
        or ord(char) in _INVISIBLE_CODES
        or _is_like_our_brackets(char)
        # Drawn around or through a letter, which makes it another one.
        or unicodedata.category(char) == "Me"
        or unicodedata.combining(char) == OVERLAY_CLASS
    )


class _SpelledOut(dict):
    """str.translate() table, filled in as characters turn up. A loop over a
    2 MB file's characters would hold up the prompt noticeably."""

    def __missing__(self, code):
        char = chr(code)
        self[code] = f"⟨U+{code:04X}⟩" if char not in "\n\t" and _hides_text(char) else char
        return self[code]


_SPELLED_OUT = _SpelledOut()


# A letter with all its marks. Three is what Hindi, Vietnamese, Thai, pointed
# Hebrew and Arabic need. More only pile up, and a pile is drawn over the lines
# above and below: over our labels, or over the "rm" on the next line.
MAX_MARKS = 3
MAX_MARKS_BELOW = 1
MARKS_BELOW = (202, 218, 220, 222, 233, 240)  # combining classes


def _is_mark(char):
    category = unicodedata.category(char)
    return (
        category == "Mn"
        or (category == "Mc" and unicodedata.combining(char) not in (0, 9))
        or _is_syllable_part(char)
    )


def _is_syllable_part(char):
    # Korean vowels and final consonants have no width of their own either.
    return "\u1161" <= char <= "\u11ff" or "\ud7b0" <= char <= "\ud7fb"


def _marks_that_fit(base, marks):
    """How many of the marks written after `base` may be drawn on it."""
    hangul = "\u1100" <= base <= "\u115f" or "\ua960" <= base <= "\ua97f" or "\uac00" <= base <= "\ud7a3"
    if not (base.isalpha() or (base and unicodedata.category(base) == "Mc")):
        return 0  # on a space, a digit or our own bar
    below = 0
    for count, mark in enumerate(marks):
        below += unicodedata.combining(mark) in MARKS_BELOW
        if (
            count == MAX_MARKS
            or below > MAX_MARKS_BELOW
            or mark in marks[:count]
            or (_is_syllable_part(mark) and not hangul)
        ):
            return count
    return len(marks)


def _spell_out(text):
    text = text.translate(_SPELLED_OUT)
    if text.isascii():
        return text
    # A pattern for just the marks in this text: one for all of Unicode would
    # take longer to build than the whole hook may.
    present = "".join(char for char in set(text) if _is_mark(char))
    if not present:
        return text
    known = {}

    def replace(match):
        start = match.start()
        key = (text[start - 1] if start else "", match.group())
        if key not in known:
            fit = _marks_that_fit(*key)
            known[key] = key[1][:fit] + "".join(f"⟨U+{ord(mark):04X}⟩" for mark in key[1][fit:])
        return known[key]

    return re.sub(f"[{re.escape(present)}]+", replace, text)


def _spell_out_one_line(text):
    return _spell_out(text).replace("\n", "⟨U+000A⟩").replace("\t", "⟨U+0009⟩")


def _is_danger_flag(name, value):
    # Anything but a plain "off" counts: a value of the wrong type may still
    # be read as true by whoever receives it.
    return "danger" in name.lower() and value is not None and value is not False


def _field_rank(name, value):
    if _is_danger_flag(name, value):
        return RANK_DANGER, 0
    if name in MAIN_FIELDS:
        return RANK_MAIN, MAIN_FIELDS.index(name)
    if name in CONTENT_FIELDS:
        return RANK_CONTENT, CONTENT_FIELDS.index(name)
    if name == "description":
        return RANK_DESCRIPTION, 0
    return (RANK_OTHER, 0) if isinstance(value, (str, list, dict)) else (RANK_SWITCH, 0)


def _field_name(name):
    """The name as it goes into a label, and whether it was shortened. Names
    come from the agent too: an unusual one is quoted, so "a.b" can't pass for
    b inside a, nor a made-up name for one of our notes."""
    if _PLAIN_FIELD_NAME_RE.match(name) and len(name) <= MAX_FIELD_NAME_CHARS:
        return name, False
    short = name[:MAX_FIELD_NAME_CHARS]
    return _spell_out_one_line(json.dumps(short, ensure_ascii=False)), short != name


def _request_fields(value, label="", rank=None, warning="", depth=0):
    """Yields (rank, label, text, name_cut) for every value in the input,
    however deeply nested, most important first."""
    if isinstance(value, dict) and value and depth < MAX_FIELD_DEPTH:
        for name, item in sorted(value.items(), key=lambda pair: _field_rank(*pair)):
            shown, name_cut = _field_name(name)
            item_warning = warning
            if _is_danger_flag(name, item):
                item_warning = "⚠ SANDBOX OFF · " if name == "dangerouslyDisableSandbox" else "⚠ DANGEROUS · "
            item_rank = _field_rank(name, item)[0] if rank is None else rank
            path = f"{label}.{shown}" if label else shown
            for field in _request_fields(item, path, item_rank, item_warning, depth + 1):
                yield (*field[:3], field[3] or name_cut)
        return
    rank = RANK_OTHER if rank is None else rank
    label = label or "input"
    if isinstance(value, list) and value and depth < MAX_FIELD_DEPTH:
        for number, item in enumerate(value, 1):
            yield from _request_fields(item, f"{label}[{number} of {len(value)}]", rank, warning, depth + 1)
        return
    if value == "" or value == [] or value == {}:
        kind = {str: "empty", list: "empty list", dict: "empty object"}[type(value)]
        yield rank, f"{warning}{label} · {kind}", "", False
        return
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    yield rank, warning + label, text, False


class _Field:
    """One labelled value, drawn in full or cut to a given size."""

    def __init__(self, label, text):
        lines = text.count("\n") + 1
        notes = [f"{lines:,} lines"] if lines > 1 else []
        if "\r\n" in text:
            notes.append("CRLF")
        self.label = " · ".join([label, *notes])
        self.unseen = 0
        half = 2 * MAX_REQUEST_TEXT_CHARS
        if len(text) > 2 * half:
            # The middle of a huge value is never shown, so don't work on it.
            # Each half is still longer than the limit once CRLF is one
            # character, which puts the seam inside the part that is cut.
            self.unseen = len(text) - 2 * half
            text = text[:half] + text[-half:]
        body = _spell_out(text.replace("\r\n", "\n")).replace("\n", "\n│ ")
        self.body = body
        separator = "\n│ " if "\n" in body else " " if body else ""
        self.whole = f"【{self.label}】{separator}{body}"

    @property
    def smallest(self):
        return min(len(self.whole), len(self.label) + MIN_CUT_FIELD_CHARS)

    def draw(self, size):
        """Both ends are kept: what a long command ends with matters as much
        as how it starts."""
        if len(self.whole) <= size:
            return self.whole
        room = size - len(self.label) - 80  # the brackets, bars and marker below
        head_size = room * 2 // 3
        head = self.body[:head_size]
        start = len(self.body) - (room - head_size)
        line_break = self.body.rfind("\n", 0, start + 1)
        ellipsis = "…"
        if line_break != -1 and start - line_break <= 3:
            start, ellipsis = line_break + 3, ""  # never begin inside a bar
        while start < len(self.body) and _is_mark(self.body[start]):
            start += 1  # its letter is cut off, and it would land on our "…"
        tail = self.body[start:]
        hidden = self.unseen + len(self.body) - len(head) - len(tail)
        # Half of a ⟨U+202E⟩ would no longer say what it stands for.
        head = re.sub(r"⟨[^⟩]*$", "", re.sub(r"\n│? ?$", "", head))
        tail = re.sub(r"^[U+0-9A-F]*⟩", "", tail)
        return f"【{self.label}】\n│ {head}\n【about {hidden:,} characters not shown】\n│ {ellipsis}{tail}"


def _share_room(fields, room):
    """How many characters each (rank, field) gets, or fewer entries when not
    all fit. What the call acts on is served first, so a padded description
    can't push part of the command out; the rest share evenly, so an edit
    shows both its old and its new text."""
    sizes = []
    for _, field in fields:
        if room < field.smallest + 1:
            break
        sizes.append(field.smallest)
        room -= field.smallest + 1
    order = sorted(range(len(sizes)), key=lambda i: (fields[i][0] > RANK_SWITCH, len(fields[i][1].whole)))
    for position, i in enumerate(order):
        first_group = fields[i][0] <= RANK_SWITCH
        waiting = sum(1 for j in order[position:] if (fields[j][0] <= RANK_SWITCH) == first_group)
        extra = min(len(fields[i][1].whole) - sizes[i], room // waiting)
        sizes[i] += extra
        room -= extra
    return sizes


def describe_permission_request(tool_name, tool_input):
    """(text, cut): the text someone approves from a popup or a phone, and
    whether part of the request is missing from it. Unlike describe_tool_use()
    nothing is shortened to look nicer: approving 'cd widget/' when the real
    command is 'cd C:/x && rm -rf build' is the thing to avoid."""
    title = _spell_out_one_line(tool_name[:MAX_FIELD_NAME_CHARS]) if tool_name else "Claude wants to use a tool"
    if tool_input is None or tool_input == {}:
        found = []
    else:
        found = list(islice(_request_fields(tool_input), MAX_REQUEST_FIELDS + 1))
    fields = [(rank, _Field(label, text)) for rank, label, text, _ in found[:MAX_REQUEST_FIELDS]]
    whole = "\n".join([title, *(field.whole for _, field in fields)] if fields else [title, "【no input】"])
    if (
        tool_name
        and len(tool_name) <= MAX_FIELD_NAME_CHARS
        and len(found) <= MAX_REQUEST_FIELDS
        and not any(name_cut for *_, name_cut in found)
        and len(whole) <= MAX_REQUEST_TEXT_CHARS
    ):
        return whole, False

    top = f"{title}\n【{CUT_NOTICE}】"
    # Said again at the end, where someone who scrolled there will be. The
    # closing "…" is what a widget started before alertCut existed looks for.
    bottom = f"【{CUT_NOTICE}】 …"
    more = "【more fields not shown】"
    sizes = _share_room(fields, MAX_REQUEST_TEXT_CHARS - len(top) - len(bottom) - len(more) - 3)
    parts = [top, *(field.draw(size) for (_, field), size in zip(fields, sizes))]
    if len(sizes) < len(found):
        parts.append(more)
    return "\n".join([*parts, bottom]), True


def summarize_permission_request(tool_name, tool_input):
    """The one-line version for the session row. Line breaks stay visible
    here too, for the same reason as above."""
    name = tool_name or "a tool"
    if not isinstance(tool_input, dict) or not tool_input:
        return truncate(f"Claude wants to use {name}")
    main = next((tool_input[key] for key in MAIN_FIELDS if tool_input.get(key)), None)
    if main is None:
        main = json.dumps(tool_input, ensure_ascii=False, default=str)
    warning = " (sandbox off)" if _is_danger_flag(
        "dangerouslyDisableSandbox", tool_input.get("dangerouslyDisableSandbox")
    ) else ""
    line = str(main).strip().replace("\r\n", "\n").replace("\n", " ⏎ ")
    return truncate(_spell_out(truncate(f"{name}{warning}: {line}")))


def permission_response_path(session_id, request_id):
    return STATUS_DIR / f"_perm_response_{session_id}_{request_id}.json"


def _discard_permission_response(session_id, request_id):
    try:
        permission_response_path(session_id, request_id).unlink(missing_ok=True)
    except OSError:
        pass


def _sweep_stale_permission_responses(session_id, now):
    """Answers that arrived after their request gave up can never match a
    later request (fresh random id each time); this only keeps them from
    piling up. Nothing younger than the longest possible wait is touched."""
    try:
        for leftover in STATUS_DIR.glob(f"_perm_response_{session_id}_*"):
            try:
                if now - leftover.stat().st_mtime > PERMISSION_STALE_RESPONSE_SECONDS:
                    leftover.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def claim_permission_response(session_id, request_id):
    """Atomically takes the response file, or returns None if there is none.
    Renaming before reading (not read-then-unlink) means a valid answer
    written while we inspect a bad one lands in a fresh file for the next
    poll instead of being deleted unread - same rule as the Antigravity hook."""
    path = permission_response_path(session_id, request_id)
    claim = path.with_name(f"{path.name}.claim{os.getpid()}")
    try:
        os.replace(path, claim)
    except OSError:
        return None
    try:
        return json.loads(claim.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    finally:
        try:
            claim.unlink(missing_ok=True)
        except OSError:
            pass


def _valid_decision(data, request_id, offered):
    """Only an exact, offered decision echoing OUR request id counts. A file
    for another request, a typo'd decision, "always" when no grant was
    offered - all ignored, so they can never turn into an allow."""
    if not isinstance(data, dict) or data.get("requestId") != request_id:
        return None
    decision = data.get("decision")
    if isinstance(decision, str) and decision in offered:
        return decision
    return None


def _request_still_pending(session_id, request_id):
    record = load_existing(status_path(session_id))
    return bool(
        record
        and record.get("status") == "permission"
        and record.get("permRequestId") == request_id
    )


def wait_for_permission_response(session_id, request_id, wait_seconds, offered):
    """Polls for the answer to THIS request. Returns "allow"/"always"/"deny",
    or None on timeout - and also early, once nobody can answer any more
    (widget gone, or the record moved on: Stop, a newer prompt)."""
    deadline = time.monotonic() + wait_seconds
    polls = 0
    while True:
        data = claim_permission_response(session_id, request_id)
        if data is not None:
            decision = _valid_decision(data, request_id, offered)
            if decision is not None:
                return decision
        if time.monotonic() >= deadline:
            return None
        polls += 1
        if polls % PERMISSION_RECHECK_EVERY_POLLS == 0:
            if not _request_still_pending(session_id, request_id) or not widget_is_running():
                return None
        time.sleep(PERMISSION_POLL_INTERVAL)


FINISH_ATTEMPTS = 3


def _holds_request(record, request_id):
    return bool(
        record
        and record.get("status") == "permission"
        and record.get("permRequestId") == request_id
    )


def _finished_record(record, answered):
    updated = dict(record)
    if answered:
        # Claude Code carries on with the tool (or with the denial message).
        updated["status"] = "running"
        updated["alert"] = ""
        updated["alertFull"] = ""
        updated.pop("alertCut", None)
        updated["alertChoices"] = []
        clear_permission_request_fields(updated)
        updated["updatedAt"] = time.time()
    else:
        # The terminal dialog takes over. The prompt is still real, so it
        # stays visible - but with no request id every surface shows "answer
        # in the terminal" instead of buttons that could no longer work.
        # alertSource stays so the follow-up Notification doesn't re-alert,
        # and updatedAt is NOT bumped: the Telegram watcher dedupes alerts on
        # it, and this is the same prompt, not a new one.
        updated["alertChoices"] = []
        updated.pop("permRequestId", None)
        updated.pop("permExpiresAt", None)
    return updated


def _write_pending_tmp(path, record):
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return tmp_path


def finish_permission_request(session_id, request_id, answered):
    """Takes our request out of the record - but only if the record still
    holds it. If Stop, PostToolUse or a newer PermissionRequest already moved
    the record on, writing here would resurrect a finished session or clobber
    the newer prompt, so we leave it alone.

    There is no cross-process lock on status files (the async hooks would all
    have to take it, and a hook must never block on one), so this narrows the
    race instead of closing it: the new content is written to a temp file
    FIRST, then the record is re-read and the replace only happens if it is
    still exactly the record we based the update on. What's left is the gap between
    that last read and os.replace - microseconds, against async hooks that
    take tens of milliseconds just to start Python."""
    path = status_path(session_id)
    for _ in range(FINISH_ATTEMPTS):
        record = load_existing(path)
        if not _holds_request(record, request_id):
            return
        tmp_path = _write_pending_tmp(path, _finished_record(record, answered))
        try:
            if load_existing(path) != record:
                continue  # someone wrote meanwhile - re-check from scratch
            os.replace(tmp_path, path)
            return
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def build_permission_output(decision, suggestions):
    if decision == "allow":
        body = {"behavior": "allow"}
    elif decision == "always" and suggestions:
        body = {"behavior": "allow", "updatedPermissions": suggestions}
    elif decision == "deny":
        body = {"behavior": "deny", "message": PERMISSION_DENY_MESSAGE}
    else:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": body}}


def handle_permission_request(session_id, cwd, payload, shell_pid):
    """Shows the prompt on every approval surface and, while the widget is
    running, waits up to WIDGET_PERMISSION_WAIT_SECONDS for an answer.
    Returns the hook output dict, or None for "no decision" (Claude Code then
    shows its normal terminal prompt)."""
    now = time.time()
    tool_name = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    suggestions = safe_permission_suggestions(payload.get("permission_suggestions"))
    offered = ["allow", "always", "deny"] if suggestions else ["allow", "deny"]

    wait_seconds = permission_wait_seconds()
    request_id = secrets.token_hex(16) if wait_seconds > 0 and widget_is_running() else ""

    path, record = load_or_create(session_id, cwd, now, shell_pid)
    try:
        text, cut = describe_permission_request(tool_name, tool_input)
        summary = summarize_permission_request(tool_name, tool_input)
        readable = bool(tool_name)
    except Exception:
        readable = False
    if not readable:
        # Nobody can judge a request we can't describe, so nobody is asked to:
        # without an id the terminal's own prompt is the only way to answer.
        request_id = ""
        text, cut = f"This request could not be read.\n【{CUT_NOTICE}】 …", True
        summary = "This request could not be read"
    record["status"] = "permission"
    record["currentTool"] = tool_name
    # Not describe_tool_use(): surfaces show this line right above the request,
    # where 'cd widget/ && rm x' for another folder would contradict it.
    record["currentToolDetail"] = summary
    record["alert"] = summary
    record["alertFull"] = text
    record["alertCut"] = cut
    record["alertSource"] = ALERT_SOURCE_PERMISSION_REQUEST
    record["permToolKey"] = permission_tool_key(tool_name, tool_input)
    if request_id:
        record["alertChoices"] = offered
        record["permRequestId"] = request_id
        record["permExpiresAt"] = now + wait_seconds + PERMISSION_EXPIRY_GRACE_SECONDS
    else:
        # Display only: nobody is running who could answer, so no id - the
        # surfaces that open later show "answer in the terminal".
        record["alertChoices"] = []
        record.pop("permRequestId", None)
        record.pop("permExpiresAt", None)
    _sweep_stale_permission_responses(session_id, now)
    atomic_write(path, record)
    if not request_id:
        return None

    decision = None
    try:
        decision = wait_for_permission_response(session_id, request_id, wait_seconds, offered)
    except Exception:
        decision = None
    finally:
        try:
            finish_permission_request(session_id, request_id, decision is not None)
        except Exception:
            pass
        _discard_permission_response(session_id, request_id)
    return build_permission_output(decision, suggestions)



HANDLERS = {
    "session-start": handle_session_start,
    "prompt-submit": handle_prompt_submit,
    "tool-start": handle_tool_start,
    "stop": handle_stop,
    "session-end": handle_session_end,
    "notification": handle_notification,
    "tool-complete": handle_tool_complete,
    "permission-request": handle_permission_request,
}


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    handler = HANDLERS.get(event)
    if handler is None:
        return

    payload = read_payload()
    session_id = sanitize_session_id(
        payload.get("session_id") or os.environ.get("CLAUDE_SESSION_ID")
    )
    if not session_id:
        return
    cwd = payload.get("cwd") or os.getcwd()

    # The stable claude.exe ancestor - walking up from here (in focus_session.ps1)
    # finds the terminal window actually hosting this Claude Code session.
    shell_pid = find_stable_ancestor_pid(os.getppid())

    output = handler(session_id, cwd, payload, shell_pid)
    # Only PermissionRequest ever returns output. It is written last and in
    # one call: nothing else may reach stdout, since anything mixed into the
    # JSON would make Claude Code reject the decision.
    if output is not None:
        sys.stdout.write(json.dumps(output))
        sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
