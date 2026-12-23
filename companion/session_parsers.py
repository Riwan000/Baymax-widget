"""Transcript readers and digest builders for the session learner.

Pure functions over transcript lines so every format quirk can be unit tested
with fixture JSONL. Nothing here touches SQLite, the network or the vault.

Why these shapes (all verified against real transcripts):
- Claude Code appends to one JSONL per session. /compact APPENDS a
  compact_boundary system entry plus a synthetic "This session is being
  continued..." user entry, so offsets stay valid and those two just have to be
  skipped. /clear and resume write NEW files, and a resume copies old history
  (same prompt uuids) into the new one, hence the seen-prompt dedupe.
- Antigravity's step_index is NOT monotonic (a conversation that gets truncated
  or rewritten restarts it at a lower number), so it cannot be the progress
  marker; it uses the same byte offset + fingerprint scheme as Claude and a
  hash of (created_at, text) as the prompt key.
"""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from companion.brain import note_sources

MAX_READ_BYTES = 4 * 1024 * 1024
FINGERPRINT_BYTES = 4096

DIGEST_MAX_CHARS = 8000
PROMPT_MAX_CHARS = 300
ASSISTANT_MAX_CHARS = 400
ASSISTANT_NOTES_KEPT = 5
MAX_FILES_LISTED = 25
MAX_COMMANDS_LISTED = 15
MIN_PROMPTS_FOR_SUMMARY = 2

TOOL_CLAUDE = "claude"
TOOL_ANTIGRAVITY = "antigravity"

_CLAUDE_EDIT_TOOLS = {
    "Edit": "file_path",
    "Write": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}
_CLAUDE_SHELL_TOOLS = ("Bash", "PowerShell")

# Antigravity tool name -> argument holding the target path (observed in real
# transcripts; the *_file_content variants use TargetFile, the others Path).
_ANTIGRAVITY_EDIT_TOOLS = {
    "write_to_file": "TargetFile",
    "replace_file_content": "TargetFile",
    "multi_replace_file_content": "TargetFile",
    "edit_file": "Path",
    "write_file": "Path",
}
_ANTIGRAVITY_SHELL_TOOLS = {"run_command": "CommandLine"}

# User entries that are Claude Code plumbing, not something the person said.
_CLAUDE_NOISE_PREFIXES = (
    "<command-name>", "<command-message>", "<command-args>",
    "<local-command", "<task-notification", "<bash-input>", "<bash-stdout", "<bash-stderr",
    "This session is being continued", "[Request interrupted", "Another Claude session",
    "[Usage limit", "[Earlier usage", "Caveat:",
)
_SYSTEM_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
_IMAGE_PLACEHOLDER = re.compile(r"\[Image(?: #\d+|: source:[^\]]*)\]")
_WHITESPACE = re.compile(r"\s+")


# =============================================================================
# Incremental file reading
# =============================================================================

def fingerprint(path, length=None):
    """'<n>:<sha1 of the first n bytes>'. n defaults to min(size, 4KB) and is
    stored with the hash because a file that starts shorter than 4KB would
    otherwise change its fingerprint just by growing."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(FINGERPRINT_BYTES if length is None else length)
    except OSError:
        return ""
    return f"{len(data)}:{hashlib.sha1(data).hexdigest()}"


def fingerprint_matches(path, stored):
    """True when the file still starts with the bytes the stored fingerprint saw."""
    if not stored:
        return True
    try:
        length = int(stored.split(":", 1)[0])
    except ValueError:
        return False
    return fingerprint(path, length) == stored


def read_new_lines(path, offset, max_bytes=MAX_READ_BYTES):
    """Returns (complete lines after offset, new offset).

    The offset only ever advances to just past the last '\\n': a line the
    writer is still appending would otherwise be parsed half-way and lost for
    good. Bytes are decoded per line with errors="replace" so one bad byte
    drops one line instead of the whole read. A backlog bigger than max_bytes
    keeps the head and the tail (starting at the next newline) and skips the
    middle, bounding memory on a transcript that grew while the learner was off.
    """
    with open(path, "rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        if size <= offset:
            return [], offset
        if size - offset <= max_bytes:
            handle.seek(offset)
            data = handle.read()
            end = data.rfind(b"\n") + 1
            return _decode_lines(data[:end]), offset + end

        half = max_bytes // 2
        handle.seek(offset)
        head = handle.read(half)
        head = head[: head.rfind(b"\n") + 1]
        tail_start = size - half
        handle.seek(tail_start)
        tail = handle.read()
    first_newline = tail.find(b"\n")
    if first_newline < 0:
        return _decode_lines(head), offset + len(head)
    tail_body = tail[first_newline + 1:]
    tail_end = tail_body.rfind(b"\n") + 1
    if tail_end == 0:
        return _decode_lines(head), offset + len(head)
    new_offset = tail_start + first_newline + 1 + tail_end
    return _decode_lines(head + tail_body[:tail_end]), new_offset


def _decode_lines(data):
    return [raw.decode("utf-8", errors="replace") for raw in data.split(b"\n") if raw.strip()]


# =============================================================================
# Shared digest model
# =============================================================================

class Burst:
    """What happened in one slice of one transcript."""

    def __init__(self):
        self.prompts = []       # (key, text) in order
        self.assistant = []     # assistant text blocks in order
        self.files = []         # unique, in first-touched order
        self.commands = []      # unique executable names
        self.cwds = []
        self.first_ts = None    # epoch seconds
        self.last_ts = None

    @property
    def prompt_keys(self):
        return [key for key, _ in self.prompts]

    def touch(self, ts):
        if ts is None:
            return
        self.first_ts = ts if self.first_ts is None else min(self.first_ts, ts)
        self.last_ts = ts if self.last_ts is None else max(self.last_ts, ts)

    def add_file(self, path):
        if path and path not in self.files:
            self.files.append(path)

    def add_command(self, command):
        exe = executable_name(command)
        if exe and exe not in self.commands:
            self.commands.append(exe)


def is_trivial(burst):
    """One-off question or nothing edited: not worth a model call or a note."""
    return len(burst.prompts) < MIN_PROMPTS_FOR_SUMMARY and not burst.files


def has_content(burst):
    return bool(burst.prompts or burst.files or burst.assistant)


_FIRST_TOKEN = re.compile(r"""^\s*&?\s*(?:"([^"]+)"|'([^']+)'|(\S+))""")
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=\S*")
_SKIPPED_PROGRAMS = ("cd", "set", "export", "echo", "sleep", "true", "pushd", "popd")


def executable_name(command):
    """First program name of a shell command line, nothing else.

    Arguments, headers, and `export KEY=...` lines routinely carry secrets, so
    only the executable is ever recorded. 'cd x && FOO=1 git push' -> 'git'.
    """
    if not isinstance(command, str):
        return ""
    for segment in re.split(r"&&|\|\||;|\|", command):
        rest = segment
        while True:
            match = _FIRST_TOKEN.match(rest)
            if not match:
                break
            token = match.group(1) or match.group(2) or match.group(3)
            if match.group(3) and _ENV_ASSIGNMENT.fullmatch(token):
                rest = rest[match.end():]
                continue
            name = re.split(r"[\\/]", token)[-1]
            name = re.sub(r"\.(exe|cmd|bat|ps1)$", "", name, flags=re.IGNORECASE)
            if name.lower() not in _SKIPPED_PROGRAMS and re.fullmatch(r"[A-Za-z0-9._\-]{1,40}", name):
                return name
            break
    return ""


# file:///c:/Users/<name>/ and C:\Users\<name>\ -> ~/ : the username has no
# business in a summary that may be synced, and models love to echo it.
_HOME_PREFIX = re.compile(r"(?:file:///)?[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"']+[\\/]+", re.IGNORECASE)


def _clean_text(text, limit):
    text = _HOME_PREFIX.sub("~/", _WHITESPACE.sub(" ", text)).strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def short_path(path):
    """Last two components: enough to recognise the file, no username/drive."""
    parts = [p for p in re.split(r"[\\/]+", str(path)) if p]
    return "/".join(parts[-2:])


# Folders that are never a project name on their own: the repo is the parent.
_GENERIC_DIRS = frozenset({
    "src", "source", "lib", "app", "apps", "components", "component", "utils", "util", "ui",
    "frontend", "backend", "client", "server", "web", "api", "scripts", "script", "tests", "test",
    "docs", "doc", "public", "static", "assets", "pages", "views", "packages", "internal", "cmd",
    "bin", "core", "common", "shared", "styles", "hooks", "services", "models", "controllers",
    "routes", "config", "configs", "build", "dist", "tools", "templates", "resources",
})
_ROOT_FILE_MARKERS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "pom.xml")
_MAX_ROOT_WALK = 15
_MAX_LABEL_PATHS = 200


def _repo_root(directory):
    """Nearest ancestor holding .git (else another project marker), if it exists
    on disk. Never returns the home folder or anything above it, where a stray
    package.json would turn the user's name into the project label."""
    try:
        start = Path(str(directory))
        home = Path.home()
        chain = []
        for current in [start, *start.parents][:_MAX_ROOT_WALK]:
            if current == home:
                break
            chain.append(current)
        for current in chain:
            if (current / ".git").exists():
                return current
        for current in chain:
            if any((current / marker).exists() for marker in _ROOT_FILE_MARKERS):
                return current
    except (OSError, ValueError):
        pass
    return None


def _path_parts(path):
    parts = [p for p in re.split(r"[\\/]+", str(path)) if p]
    return parts[1:] if parts and re.fullmatch(r"[A-Za-z]:", parts[0]) else parts


def _meaningful_name(parts):
    """Last component that isn't a generic folder (src, components, ...).
    Empty when that would be a bare home folder or a drive root."""
    parts = list(parts)
    while parts and parts[-1].lower() in _GENERIC_DIRS:
        parts.pop()
    if not parts or (len(parts) >= 2 and parts[-2].lower() == "users") or parts[-1].lower() == "users":
        return ""
    return parts[-1]


def _common_prefix(paths):
    split = [_path_parts(p) for p in paths]
    prefix = []
    for column in zip(*split):
        if len({c.lower() for c in column}) != 1:
            break
        prefix.append(column[0])
    return prefix


def project_label(burst, fallback):
    """The repo a burst worked in.

    Working folders and edited files vote for their repo root (nearest .git /
    pyproject / package.json that exists on disk). When nothing exists on disk
    (moved or deleted project) the most common working folder is used, else the
    common ancestor of the edited files, each minus generic suffixes like
    src/components - an edited file's own folder alone is usually "components".
    """
    file_dirs = [str(Path(str(f)).parent) for f in burst.files[:_MAX_LABEL_PATHS]]
    candidates = list(burst.cwds[:_MAX_LABEL_PATHS]) + file_dirs
    roots = Counter(r.name for r in (_repo_root(c) for c in candidates) if r is not None and r.name)
    if roots:
        return roots.most_common(1)[0][0]
    if burst.cwds:
        top_cwd = Counter(burst.cwds).most_common(1)[0][0]
        name = _meaningful_name(_path_parts(top_cwd))
        if name:
            return name
    if file_dirs:
        name = _meaningful_name(_common_prefix(file_dirs))
        if name:
            return name
    return fallback


# =============================================================================
# Claude Code
# =============================================================================

def _claude_user_text(message):
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "\n".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    if not isinstance(content, str):
        return ""
    text = _IMAGE_PLACEHOLDER.sub("", _SYSTEM_REMINDER.sub("", content)).strip()
    if text.startswith(_CLAUDE_NOISE_PREFIXES):
        return ""
    return _clean_text(text, PROMPT_MAX_CHARS)


def _claude_assistant_parts(message):
    """(text, tool_use blocks) of an assistant message."""
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content, []
    texts, tools = [], []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            texts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            tools.append(block)
    return "\n".join(texts), tools


def _record_claude_tool(burst, block):
    name = block.get("name")
    args = block.get("input") if isinstance(block.get("input"), dict) else {}
    if name in _CLAUDE_EDIT_TOOLS:
        burst.add_file(args.get(_CLAUDE_EDIT_TOOLS[name]))
    elif name in _CLAUDE_SHELL_TOOLS:
        burst.add_command(args.get("command"))


def _entry_epoch(entry, key):
    return note_sources.to_epoch(entry.get(key))


def parse_claude_lines(lines, enabled_at, is_seen=lambda key: False):
    """Builds a Burst from Claude Code transcript lines.

    enabled_at (epoch) drops history older than the moment the learner was
    switched on, so the first run never mass-summarizes the past.
    is_seen(prompt_uuid) drops prompts summarized before; the assistant work
    that follows a seen prompt is dropped with it, because a resumed session
    replays whole old turns, not just the prompts.
    """
    burst = Burst()
    skipping = False
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant"):
            continue
        if entry.get("isSidechain") or entry.get("isMeta") or entry.get("isCompactSummary"):
            continue
        ts = _entry_epoch(entry, "timestamp")
        if ts is None or ts < enabled_at:
            continue  # no timestamp = cannot be proven newer than the backfill cutoff
        message = entry.get("message")

        if entry["type"] == "user":
            text = _claude_user_text(message)
            if not text:
                continue
            key = str(entry.get("uuid") or "")
            skipping = bool(key) and is_seen(key)
            if skipping:
                continue
            burst.prompts.append((key or _hash_key("claude", entry.get("timestamp"), text), text))
        elif skipping:
            continue
        else:
            text, tools = _claude_assistant_parts(message)
            text = _clean_text(text, ASSISTANT_MAX_CHARS)
            if text:
                burst.assistant.append(text)
            for block in tools:
                _record_claude_tool(burst, block)

        burst.touch(ts)
        cwd = entry.get("cwd")
        if isinstance(cwd, str) and cwd:
            burst.cwds.append(cwd)
    return burst


# =============================================================================
# Google Antigravity
# =============================================================================

_USER_REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.DOTALL)
_UPPER_TAG_BLOCK = re.compile(r"<[A-Z_]+>.*?</[A-Z_]+>", re.DOTALL)


def _hash_key(*parts):
    digest = hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()
    return f"{parts[0]}:{digest[:24]}"


def _antigravity_prompt(content):
    """Same extraction the Antigravity hook uses for the widget's task line."""
    text = content or ""
    match = _USER_REQUEST.search(text)
    if match:
        text = match.group(1)
    return _clean_text(_UPPER_TAG_BLOCK.sub("", text), PROMPT_MAX_CHARS)


def _antigravity_arg(args, name):
    """Tool args are stored JSON-encoded inside the JSON ("\\"C:\\\\x\\"")."""
    value = args.get(name) if isinstance(args, dict) else None
    if isinstance(value, str) and len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        try:
            decoded = json.loads(value)
        except ValueError:
            return value
        return decoded if isinstance(decoded, str) else value
    return value if isinstance(value, str) else ""


def _record_antigravity_tool(burst, call):
    name = call.get("name") if isinstance(call, dict) else None
    args = call.get("args") if isinstance(call, dict) else None
    if name in _ANTIGRAVITY_EDIT_TOOLS:
        burst.add_file(_antigravity_arg(args, _ANTIGRAVITY_EDIT_TOOLS[name]))
    elif name in _ANTIGRAVITY_SHELL_TOOLS:
        burst.add_command(_antigravity_arg(args, _ANTIGRAVITY_SHELL_TOOLS[name]))
        cwd = _antigravity_arg(args, "Cwd")
        if cwd:
            burst.cwds.append(cwd)


def parse_antigravity_lines(lines, enabled_at, is_seen=lambda key: False, conversation_id="", rereading=True):
    """Builds a Burst from Antigravity transcript.jsonl lines (see Claude twin).

    conversation_id scopes prompt identity: keyed on (step_index, text) alone,
    "yes" or a daily scheduled prompt at step 0 in one conversation silently
    dropped the same prompt - and all the work after it - in another.
    """
    burst = Burst()
    skipping = False
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind not in ("USER_INPUT", "PLANNER_RESPONSE"):
            continue
        ts = _entry_epoch(entry, "created_at")
        if ts is None or ts < enabled_at:
            continue

        if kind == "USER_INPUT":
            text = _antigravity_prompt(entry.get("content"))
            if not text:
                continue
            # A retried turn re-logs its prompt with the same step_index and text but
            # a fresh created_at, and the RETRY is the attempt that actually ran - its
            # responses hold the edits. So an in-burst repeat only drops the duplicate
            # prompt text and keeps the work. Only keys summarized in an earlier burst
            # (a rewritten file re-read from 0) skip the work that follows them.
            #
            # The same holds across bursts in normal incremental reading: an abandoned
            # attempt can idle past idle_minutes, get summarized (its key marked seen),
            # and the retry lands in the NEXT burst. Skipping work there lost the main
            # edit, and dropping just the prompt text left the summary without the
            # request (the abandoned burst is usually too trivial to have been saved).
            # So is_seen only applies when rereading=True (offset reset to 0) - the one
            # case where the prompt and its work really were summarized already.
            key = _hash_key("antigravity", conversation_id, entry.get("step_index"), text)
            if key in burst.prompt_keys:
                skipping = False
                continue
            skipping = rereading and is_seen(key)
            if skipping:
                continue
            burst.prompts.append((key, text))
        elif skipping:
            continue
        else:
            text = _clean_text(entry.get("content") or "", ASSISTANT_MAX_CHARS)
            if text:
                burst.assistant.append(text)
            for call in entry.get("tool_calls") or []:
                _record_antigravity_tool(burst, call)
        burst.touch(ts)
    return burst


# =============================================================================
# Digest
# =============================================================================

TOOL_LABELS = {TOOL_CLAUDE: "Claude Code", TOOL_ANTIGRAVITY: "Google Antigravity"}


def build_digest(burst, tool, project, max_chars=DIGEST_MAX_CHARS):
    """Compact plain-text account of the burst for the summarizer.

    Only user prompts, the last few assistant notes, edited file paths and
    executable names go in; tool output and command arguments never do.
    """
    lines = [f"Tool: {TOOL_LABELS.get(tool, tool)}", f"Project: {project}", "", "User requests, in order:"]
    lines.extend(f"- {text}" for _, text in burst.prompts)
    if burst.files:
        lines += ["", "Files edited:"]
        lines.extend(f"- {short_path(p)}" for p in burst.files[:MAX_FILES_LISTED])
        if len(burst.files) > MAX_FILES_LISTED:
            lines.append(f"- ...and {len(burst.files) - MAX_FILES_LISTED} more")
    if burst.commands:
        lines += ["", "Programs run (names only): " + ", ".join(burst.commands[:MAX_COMMANDS_LISTED])]
    if burst.assistant:
        lines += ["", "Latest assistant notes:"]
        lines.extend(f"- {text}" for text in burst.assistant[-ASSISTANT_NOTES_KEPT:])
    return cap_head_tail("\n".join(lines), max_chars)


def cap_head_tail(text, max_chars):
    """Keeps the start (the requests) and the end (the outcome), drops the middle."""
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.6)
    tail = max_chars - head
    return f"{text[:head]}\n...[middle omitted]...\n{text[-tail:]}"
