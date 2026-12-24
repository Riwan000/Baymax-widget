#!/usr/bin/env python
"""Google Antigravity hook: reports session status to the widget.

Invoked by Antigravity lifecycle hooks (PreInvocation, PreToolUse,
PostToolUse, Stop) with the event name as argv[1] and the hook JSON payload
on stdin. Writes one status file per session to STATUS_DIR so the desktop
widget can render live project/task/status across every open Antigravity
agent session.

Must never raise or block: any failure here should be invisible to
Antigravity, so everything runs inside a top-level try/except, always outputs
valid JSON response to stdout as required by the hook contract, and exits 0.
"""

import os
import sys
import time
import json
import subprocess
from pathlib import Path
from datetime import datetime, timezone
import re
import csv
import secrets

# --- Constants & Configuration ---
TH32CS_SNAPPROCESS = 0x00000002
MAX_ANCESTOR_DEPTH = 15
MAX_STDIN_BYTES = 1024 * 1024
CONTEXT_TAIL_BYTES = 250_000
MAX_TASK_CHARS = 100
MAX_ALERT_FULL_CHARS = 2000
PERM_POLL_INTERVAL = 0.1
PERM_POLL_TIMEOUT = 30.0
PERM_STALE_AFTER_SECONDS = 2 * PERM_POLL_TIMEOUT

# Directory paths
HOOK_DIR = Path(__file__).resolve().parent
WIDGET_DIR = HOOK_DIR.parent
STATUS_DIR = Path(os.environ.get("STATUS_DIR", Path.home() / ".claude" / "widget-status"))
HISTORY_CSV_PATH = Path(os.environ.get("HISTORY_CSV_PATH", WIDGET_DIR / "history.csv"))

# Widget application detection
WIDGET_APP = Path(os.environ.get("WIDGET_APP", WIDGET_DIR / "app.py"))
if not WIDGET_APP.exists():
    for candidate in ("widget.py", "main.py", "gui.py"):
        if (WIDGET_DIR / candidate).exists():
            WIDGET_APP = WIDGET_DIR / candidate
            break

_venv_pythonw = WIDGET_DIR / ".venv" / "Scripts" / "pythonw.exe"
_py_executable = Path(sys.executable)
_pythonw_cand = _py_executable.with_name("pythonw.exe")

if _venv_pythonw.exists():
    WIDGET_PYTHONW = _venv_pythonw
elif _pythonw_cand.exists():
    WIDGET_PYTHONW = _pythonw_cand
else:
    WIDGET_PYTHONW = _py_executable

# Process inspection setup via ctypes
try:
    import ctypes
    from ctypes import wintypes
    _HAS_CTYPES = True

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
except Exception:
    _HAS_CTYPES = False
    _PROCESSENTRY32 = None


def _snapshot_processes():
    """Returns {pid: (parent_pid, exe_name_lower)} for every running process."""
    if not _HAS_CTYPES:
        return {}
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


KNOWN_AGENT_EXES = {
    "agy.exe",
    "antigravity.exe",
    "claude.exe",
    "code.exe",
    "cursor.exe",
    "electron.exe",
    "node.exe",
}


def find_stable_ancestor_pid(start_pid):
    """Walks up the process tree to find the stable CLI or IDE process."""
    processes = _snapshot_processes()
    current = start_pid
    for _ in range(MAX_ANCESTOR_DEPTH):
        info = processes.get(current)
        if info is None:
            break
        parent_pid, name = info
        if name in KNOWN_AGENT_EXES:
            return current
        if not parent_pid or parent_pid == current:
            break
        current = parent_pid
    return start_pid


def sanitize_session_id(raw):
    value = re.sub(r"[^a-zA-Z0-9_-]", "-", raw or "")
    value = re.sub(r"-{2,}", "-", value).strip("-")
    return value or None


_RESPONSE = {"sent": False}


def respond(obj):
    """Writes the JSON answer Antigravity reads. main()'s fallback checks the
    flag, so a handler that already answered is never followed by a second,
    contradicting answer."""
    _RESPONSE["sent"] = True
    print(json.dumps(obj), flush=True)


def pre_tool_use_fallback(payload):
    """Decision for a PreToolUse we could not handle normally (bad payload,
    missing session id, any exception). Fails CLOSED: only a tool we can
    positively identify as not gated may fail open. With gating disabled
    (PERMISSION_GATED_TOOLS empty, the default) nothing is gated, so the
    original never-lock-Antigravity-out behavior is kept."""
    if not PERMISSION_GATED_TOOLS:
        return {"decision": "allow"}
    try:
        tool_call = payload.get("toolCall") if isinstance(payload, dict) else None
        name = tool_call.get("name") if isinstance(tool_call, dict) else None
        if isinstance(name, str) and name and name not in PERMISSION_GATED_TOOLS:
            return {"decision": "allow"}
    except Exception:
        pass
    return {"decision": "deny"}


def fallback_response(event, payload=None):
    kind = normalize_event(event)
    if kind == "pretooluse":
        return pre_tool_use_fallback(payload)
    if kind == "preinvocation":
        return {"injectSteps": []}
    return {}


def normalize_event(event):
    return re.sub(r"[-_\s]", "", str(event or "")).lower()


def read_payload():
    try:
        data = sys.stdin.read(MAX_STDIN_BYTES) if not sys.stdin.isatty() else ""
        if not data.strip():
            return {}
        return json.loads(data)
    except Exception:
        return {}


def status_path(session_id):
    return STATUS_DIR / f"{session_id}.json"


def load_existing(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # A non-object file ([1], "x") would make every later record[...] = ...
    # raise; treat it as absent and let the caller rebuild the record.
    return data if isinstance(data, dict) else None


def atomic_write(path, record):
    try:
        STATUS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
        tmp_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        try:
            os.replace(tmp_path, path)
        except OSError:
            # Fallback if Windows file lock temporarily prevents atomic replacement
            path.write_text(json.dumps(record, indent=2), encoding="utf-8")
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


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


def append_to_history(record, tool="antigravity"):
    """Appends a completed turn to HISTORY_CSV_PATH."""
    try:
        turn_started = record.get("turnStartedAt")
        if turn_started and record.get("lastLoggedTurn") == turn_started:
            return

        csv_path = HISTORY_CSV_PATH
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
    match = CD_COMMAND_RE.match(command)
    if not match:
        return None
    raw_path, rest = match.group(1), match.group(2)
    path = raw_path.strip("\"'")
    folder = Path(path.rstrip("/\\")).name or path
    short = f"cd {folder}/"
    return f"{short} && {rest}" if rest else short


def describe_tool_use(tool_name, tool_input):
    """Human-readable string for what an Antigravity tool is doing."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}

    def file_name(key):
        path = tool_input.get(key)
        return Path(str(path)).name if path else ""

    if tool_name in ("view_file", "Read", "NotebookEdit"):
        name = file_name("AbsolutePath") or file_name("file_path")
        return f"Reading {name}" if name else "Reading a file"
    if tool_name in ("replace_file_content", "Edit"):
        name = file_name("TargetFile") or file_name("file_path")
        return f"Editing {name}" if name else "Editing a file"
    if tool_name in ("write_to_file", "Write"):
        name = file_name("TargetFile") or file_name("file_path")
        return f"Writing {name}" if name else "Writing a file"
    if tool_name in ("run_command", "Bash"):
        command = str(tool_input.get("CommandLine") or tool_input.get("command") or "").strip()
        if not command:
            return "Running a command"
        return _shorten_cd_command(command) or f"Running {command}"
    if tool_name in ("grep_search", "Grep"):
        pattern = tool_input.get("Query") or tool_input.get("pattern")
        return f"Searching for {pattern}" if pattern else "Searching code"
    if tool_name in ("find_by_name", "Glob"):
        pattern = tool_input.get("Pattern") or tool_input.get("pattern")
        return f"Finding {pattern}" if pattern else "Finding files"
    if tool_name in ("read_url_content", "WebFetch"):
        url = tool_input.get("Url") or tool_input.get("url")
        return f"Fetching {url}" if url else "Fetching a page"
    if tool_name in ("search_web", "WebSearch"):
        query = tool_input.get("query")
        return f"Searching {query}" if query else "Searching the web"
    if tool_name in ("invoke_subagent", "Task"):
        role = ""
        subagents = tool_input.get("Subagents")
        if isinstance(subagents, list) and subagents and isinstance(subagents[0], dict):
            role = subagents[0].get("Role") or subagents[0].get("TypeName") or ""
        desc = role or tool_input.get("description")
        return f"Delegating: {desc}" if desc else "Delegating to a subagent"
    if tool_name == "define_subagent":
        name = tool_input.get("name")
        return f"Defining subagent {name}" if name else "Defining subagent"
    if tool_name == "manage_subagents":
        action = tool_input.get("Action")
        return f"Managing subagents ({action})" if action else "Managing subagents"
    if tool_name == "manage_task":
        action = tool_input.get("Action")
        return f"Managing task ({action})" if action else "Managing task"
    if tool_name == "schedule":
        return "Scheduling task"
    if tool_name == "ask_question":
        return "Asking a question"
    if tool_name == "generate_image":
        name = tool_input.get("ImageName")
        return f"Generating image {name}" if name else "Generating image"
    if tool_name == "TodoWrite":
        return "Updating task list"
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


# Loaded on first use, not at import: tiktoken.get_encoding() took ~10s per
# hook run, and most events (every PreToolUse, including a gated one the user
# is waiting on) never estimate tokens at all.
_ENCODER_UNLOADED = object()
_TIKTOKEN_ENCODER = _ENCODER_UNLOADED


def _get_encoder():
    global _TIKTOKEN_ENCODER
    if _TIKTOKEN_ENCODER is _ENCODER_UNLOADED:
        try:
            import tiktoken
            _TIKTOKEN_ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _TIKTOKEN_ENCODER = None
    return _TIKTOKEN_ENCODER


def estimate_tokens(text):
    """Fast token count for a text string using tiktoken with a safe fallback."""
    if not text:
        return 0
    s = str(text)
    encoder = _get_encoder()
    if encoder is not None:
        try:
            return len(encoder.encode(s, disallowed_special=()))
        except Exception:
            pass
    return max(1, len(s) // 4)


def _step_tokens(step):
    """Returns (tokens_in, tokens_out) for a single transcript step."""
    if not isinstance(step, dict):
        return 0, 0
    stype = step.get("type")
    inp = 0
    out = 0

    if stype == "PLANNER_RESPONSE":
        thinking = step.get("thinking")
        if thinking:
            out += estimate_tokens(thinking)
        content = step.get("content")
        if content:
            out += estimate_tokens(content)
        for tc in step.get("tool_calls") or []:
            if isinstance(tc, dict):
                name = tc.get("name") or ""
                args = tc.get("args") or {}
                args_str = json.dumps(args) if isinstance(args, dict) else str(args)
                out += estimate_tokens(f"{name} {args_str}")
    else:
        content = step.get("content")
        if content:
            inp += estimate_tokens(content)

    return inp, out


def transcript_size(transcript_path):
    """Byte offset marking end of transcript so far."""
    if not transcript_path:
        return 0
    try:
        return Path(transcript_path).stat().st_size
    except OSError:
        return 0


def find_latest_turn_offset(transcript_path):
    """Finds the byte offset of the latest USER_INPUT line in the transcript."""
    if not transcript_path:
        return 0
    try:
        path = Path(transcript_path)
        if not path.exists():
            return 0
        size = path.stat().st_size
        chunk_size = min(size, CONTEXT_TAIL_BYTES)
        with open(path, "rb") as handle:
            handle.seek(size - chunk_size)
            data = handle.read()
    except OSError:
        return 0

    cur_pos = size - chunk_size
    last_user_offset = 0
    for line in data.splitlines(True):
        if b'"USER_INPUT"' in line or b"'USER_INPUT'" in line:
            last_user_offset = cur_pos
        cur_pos += len(line)
    return last_user_offset


def sum_turn_tokens(transcript_path, offset):
    """Sums tokens (input, output) generated during the current turn."""
    if not transcript_path:
        return None
    try:
        path = Path(transcript_path)
        if not path.exists():
            return None
        size = path.stat().st_size
        if offset is None:
            offset = find_latest_turn_offset(transcript_path)
        if offset > size:
            offset = 0
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            handle.seek(offset)
            new_content = handle.read()
    except OSError:
        return None

    tokens_in = 0
    tokens_out = 0
    for line in new_content.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            step = json.loads(line)
        except ValueError:
            continue
        inp, out = _step_tokens(step)
        tokens_in += inp
        tokens_out += out

    if tokens_in == 0 and tokens_out == 0:
        return None
    return {"input": tokens_in, "output": tokens_out}


def latest_context_size(transcript_path):
    """Cumulative context tokens across recent conversation history in the transcript."""
    if not transcript_path:
        return None
    try:
        path = Path(transcript_path)
        if not path.exists():
            return None
        size = path.stat().st_size
        with open(path, "rb") as handle:
            if size > CONTEXT_TAIL_BYTES:
                handle.seek(size - CONTEXT_TAIL_BYTES)
            content = handle.read().decode("utf-8", errors="ignore")
    except OSError:
        return None

    total_tokens = 0
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            step = json.loads(line)
        except ValueError:
            continue
        inp, out = _step_tokens(step)
        total_tokens += inp + out

    return total_tokens if total_tokens > 0 else None


def extract_latest_prompt(transcript_path):
    """Extracts the latest user request text from the Antigravity transcript."""
    if not transcript_path:
        return ""
    try:
        path = Path(transcript_path)
        if not path.exists():
            return ""
        size = path.stat().st_size
        with open(path, "rb") as handle:
            if size > 100_000:
                handle.seek(size - 100_000)
            content = handle.read().decode("utf-8", errors="ignore")
    except OSError:
        return ""

    for line in reversed(content.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") == "USER_INPUT":
            text = entry.get("content") or ""
            match = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", text, re.DOTALL)
            if match:
                text = match.group(1).strip()
            text = re.sub(r"<[A-Z_]+>.*?</[A-Z_]+>", "", text, flags=re.DOTALL).strip()
            return truncate(text)
    return ""


def load_or_create(session_id, cwd, now, shell_pid, tool="antigravity"):
    path = status_path(session_id)
    record = load_existing(path) or {
        "sessionId": session_id,
        "task": "",
        "status": "idle",
        "startedAt": now,
        "tool": tool,
    }
    record["tool"] = tool
    record["cwd"] = cwd
    record["project"] = Path(cwd).name or cwd
    record["updatedAt"] = now
    record["shellPid"] = shell_pid
    return path, record


def spawn_widget():
    # See widget_status.spawn_widget: a throwaway HOME defeats the app's
    # single-instance lock, so test runs opt out of launching it.
    if os.environ.get("WIDGET_NO_SPAWN"):
        return
    try:
        # See widget_status.spawn_widget.
        if (STATUS_DIR / "_off").exists():
            return
        if not WIDGET_PYTHONW.exists() or not WIDGET_APP.exists():
            return
        flags = 0
        if sys.platform == "win32":
            flags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
        subprocess.Popen(
            [str(WIDGET_PYTHONW), str(WIDGET_APP)],
            creationflags=flags,
            close_fds=True,
        )
    except Exception:
        pass


def handle_pre_invocation(session_id, cwd, payload, shell_pid):
    now = time.time()
    path, record = load_or_create(session_id, cwd, now, shell_pid, tool="antigravity")
    record["status"] = "running"
    record["currentTool"] = ""
    record["currentToolDetail"] = ""
    record["turnStartedAt"] = now

    transcript_path = payload.get("transcriptPath")
    if transcript_path:
        record["transcriptPath"] = transcript_path
        record["transcriptOffset"] = find_latest_turn_offset(transcript_path)
        prompt = extract_latest_prompt(transcript_path)
        if prompt:
            record["prompt"] = prompt
            record["task"] = prompt

    model = payload.get("modelName")
    if model:
        record["model"] = model

    if "languageIcon" not in record:
        record["languageIcon"] = detect_language_icon(cwd)

    atomic_write(path, record)
    spawn_widget()
    respond({"injectSteps": []})


# Tools that require explicit user approval via popup before running.
_ENV_GATED = os.environ.get("AGY_GATED_TOOLS")
if _ENV_GATED is not None:
    PERMISSION_GATED_TOOLS = {t.strip() for t in _ENV_GATED.split(",") if t.strip()}
else:
    PERMISSION_GATED_TOOLS = set()


def _perm_response_path(session_id, request_id):
    """Where the widget writes the user's decision for ONE permission request.
    Keyed by request id as well as session, so concurrent gated calls in one
    session never consume each other's answers."""
    return STATUS_DIR / f"_perm_response_{session_id}_{request_id}.json"


def _new_perm_request_id():
    return secrets.token_hex(16)


def _discard_perm_response(session_id, request_id):
    try:
        _perm_response_path(session_id, request_id).unlink(missing_ok=True)
    except Exception:
        pass


def _sweep_stale_perm_responses(session_id, now=None):
    """Deletes answers that arrived after their request timed out. They can't
    answer anything (no future request reuses a random id), this just keeps
    them from piling up. Only files older than any live request can be."""
    now = time.time() if now is None else now
    try:
        for leftover in STATUS_DIR.glob(f"_perm_response_{session_id}_*"):
            try:
                if now - leftover.stat().st_mtime > PERM_STALE_AFTER_SECONDS:
                    leftover.unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass


def _claim_perm_response(session_id, request_id):
    """Atomically takes ownership of the response file, or returns None.

    Renaming before reading (instead of read-then-unlink) means a valid
    answer the widget writes while we inspect a bad one lands in a fresh
    file we pick up next poll, rather than being deleted unread."""
    rpath = _perm_response_path(session_id, request_id)
    claim = rpath.with_name(f"{rpath.name}.claim{os.getpid()}")
    try:
        os.replace(rpath, claim)
    except OSError:
        return None
    try:
        return json.loads(claim.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    finally:
        try:
            claim.unlink(missing_ok=True)
        except Exception:
            pass


def _wait_for_perm_response(session_id, request_id):
    """Polls for the widget's answer to THIS request. Anything that isn't a
    dict echoing our requestId - a response to an earlier request that timed
    out, a malformed file - is consumed and ignored, never treated as an
    answer. Only an exact "allow" approves; everything else denies."""
    deadline = time.time() + PERM_POLL_TIMEOUT
    while time.time() < deadline:
        data = _claim_perm_response(session_id, request_id)
        if isinstance(data, dict) and data.get("requestId") == request_id:
            return "allow" if str(data.get("decision", "")).lower() == "allow" else "deny"
        time.sleep(PERM_POLL_INTERVAL)
    return "deny"


def _handle_gated_tool(path, record, session_id, tool_name, tool_args):
    """Holds a gated tool until the user answers in the widget. Fails CLOSED:
    main()'s catch-all fallback answers "allow" (Antigravity must never be
    locked out by a hook bug), which for a gated tool would mean running it
    unapproved - so every failure in here becomes a deny instead."""
    decision = "deny"
    request_id = ""
    try:
        detail = truncate(describe_tool_use(tool_name, tool_args))
        full_desc = f"Tool: {tool_name}"
        if detail and detail != f"Using {tool_name}":
            full_desc = f"{full_desc} — {detail}"

        request_id = _new_perm_request_id()
        # Answers to earlier, timed-out requests can't match this request's
        # file name or nonce; sweep the old ones so they don't accumulate.
        _sweep_stale_perm_responses(session_id)

        record["status"] = "permission"
        record["currentTool"] = tool_name
        record["currentToolDetail"] = detail
        full = " ".join(full_desc.split())
        record["alertFull"] = full[:MAX_ALERT_FULL_CHARS]
        record["alertChoices"] = ["allow", "deny"]
        record["alert"] = truncate(full_desc)
        record["permRequestId"] = request_id
        atomic_write(path, record)

        decision = _wait_for_perm_response(session_id, request_id)
    except Exception:
        decision = "deny"

    try:
        record["status"] = "running"
        record["alert"] = ""
        record["alertFull"] = ""
        record["alertChoices"] = []
        record["permRequestId"] = ""
        record["updatedAt"] = time.time()
        atomic_write(path, record)
        _discard_perm_response(session_id, request_id)
    except Exception:
        pass

    respond({"decision": decision})


def handle_pre_tool_use(session_id, cwd, payload, shell_pid):
    path, record = load_or_create(session_id, cwd, time.time(), shell_pid, tool="antigravity")
    tool_call = payload.get("toolCall") or {}
    tool_name = tool_call.get("name") or ""
    tool_args = tool_call.get("args") or {}

    if PERMISSION_GATED_TOOLS and not (isinstance(tool_name, str) and tool_name):
        # Gating is on and we can't tell which tool this is: it might be a
        # gated one, so it must not run unapproved.
        respond({"decision": "deny"})
        return

    if tool_name in PERMISSION_GATED_TOOLS:
        _handle_gated_tool(path, record, session_id, tool_name, tool_args)
        return

    # Non-gated tool: track status and allow immediately
    record["status"] = "running"
    record["currentTool"] = tool_name
    record["currentToolDetail"] = truncate(describe_tool_use(tool_name, tool_args))
    atomic_write(path, record)
    respond({"decision": "allow"})


def handle_post_tool_use(session_id, cwd, payload, shell_pid):
    path = status_path(session_id)
    record = load_existing(path)
    if record is not None:
        record["updatedAt"] = time.time()
        record["shellPid"] = shell_pid
        atomic_write(path, record)
    respond({})


def handle_stop(session_id, cwd, payload, shell_pid):
    now = time.time()
    path, record = load_or_create(session_id, cwd, now, shell_pid, tool="antigravity")
    record["status"] = "finished"
    record["currentTool"] = ""
    record["currentToolDetail"] = ""

    transcript_path = payload.get("transcriptPath") or record.get("transcriptPath")
    if transcript_path:
        record["transcriptPath"] = transcript_path

    tokens = sum_turn_tokens(transcript_path, record.get("transcriptOffset"))
    if tokens is not None:
        record["tokens"] = tokens

    context_tokens = latest_context_size(transcript_path)
    if context_tokens is not None:
        record["contextTokens"] = context_tokens

    if transcript_path:
        record["transcriptOffset"] = transcript_size(transcript_path)

    model = payload.get("modelName")
    if model:
        record["model"] = model

    turn_started = record.get("turnStartedAt")
    if turn_started:
        record["turnDuration"] = round(max(0.0, now - turn_started), 2)

    append_to_history(record, tool="antigravity")
    atomic_write(path, record)
    respond({"decision": "allow"})


HANDLERS = {
    "preinvocation": handle_pre_invocation,
    "pretooluse": handle_pre_tool_use,
    "posttooluse": handle_post_tool_use,
    "stop": handle_stop,
}


def _clean_cwd(payload):
    workspace_paths = payload.get("workspacePaths")
    candidates = []
    if isinstance(workspace_paths, list) and workspace_paths:
        candidates.append(workspace_paths[0])
    candidates.append(payload.get("cwd"))
    for candidate in candidates:
        if isinstance(candidate, str) and candidate:
            return candidate
    return os.getcwd()


def main(event=None):
    """Every path ends in exactly one respond(). Errors anywhere answer with
    fallback_response(), which denies a PreToolUse that is (or might be)
    gated - an exception must never turn into an approval."""
    event = event if event is not None else (sys.argv[1] if len(sys.argv) > 1 else "")
    payload = {}
    _RESPONSE["sent"] = False
    try:
        # Event names are normalized ("pre-tool-use", "PreToolUse",
        # "pretooluse" all match): an unrecognized spelling of PreToolUse
        # used to skip the gate entirely and answer "allow".
        handler = HANDLERS.get(normalize_event(event))
        if handler is None:
            respond(fallback_response(event))
            return

        payload = read_payload()
        if not isinstance(payload, dict):
            payload = {}
        session_id = sanitize_session_id(
            str(payload.get("conversationId") or payload.get("sessionId") or "")
        )
        if not session_id:
            respond(fallback_response(event, payload))
            return

        shell_pid = find_stable_ancestor_pid(os.getppid())
        handler(session_id, _clean_cwd(payload), payload, shell_pid)
    except Exception:
        pass
    finally:
        try:
            if not _RESPONSE["sent"]:
                respond(fallback_response(event, payload))
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
