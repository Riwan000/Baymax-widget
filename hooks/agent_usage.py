"""Shared, stdlib-only readers for AI coding-agent token usage (Claude Code, OpenCode).

SOURCE OF TRUTH: engineer-harness/harness_core/agent_usage.py
Copies (e.g. Rafiq-widget/hooks/agent_usage.py) are synced byte-for-byte with
    python -m harness_cli sync-usage --target <dir>
Never edit a copy in place; edit this file and re-sync. `sync-usage --check` reports drift.

Constraints every consumer relies on:
- Stdlib only, importable by a bare system Python (Rafiq hooks run outside any venv).
- Every reader fails soft: missing, locked or reshaped data yields None (or an entry in
  `errors`), never an exception into the caller.

Accounting rules (each exists because the naive version was wrong):
- Claude Code writes one API message across several transcript lines that repeat the same
  usage object, so usage is deduplicated by message id, never summed per line.
- "Context" is input + cache-read + cache-write of the most recent call (what is resent each
  turn). "Fresh" per-turn totals are input + output only; cache figures are reported apart.
- OpenCode's `claude-agent` provider is backed by Claude Code, whose transcripts already
  hold the same calls; usage_in_window skips those OpenCode rows by default so a call is
  never counted twice.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
OPENCODE_DB_NAMES = ("opencode-local.db", "opencode.db")
CLAUDE_BACKED_OPENCODE_PROVIDERS = frozenset({"claude-agent"})
DEFAULT_CLAUDE_TAIL_BYTES = 200_000
MAX_ERRORS = 20

USAGE_KEYS = ("input", "output", "cacheRead", "cacheWrite", "reasoning")


# --------------------------------------------------------------------------- usage records


def empty_usage():
    """Zeroed usage record: token categories plus message count and provider-reported cost."""
    return {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "reasoning": 0, "messages": 0, "costUsd": 0.0}


def _int(value):
    if isinstance(value, bool):
        return 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value):
    if isinstance(value, bool):
        return 0.0
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def add_usage(total, part):
    """Add `part` into `total` in place and return `total`."""
    for key in USAGE_KEYS:
        total[key] = _int(total.get(key)) + _int(part.get(key))
    total["messages"] = _int(total.get("messages")) + _int(part.get("messages"))
    total["costUsd"] = round(_float(total.get("costUsd")) + _float(part.get("costUsd")), 6)
    return total


def total_tokens(usage):
    """Everything billed as tokens: input + output + cache read + cache write."""
    return sum(_int(usage.get(k)) for k in ("input", "output", "cacheRead", "cacheWrite"))


def fresh_tokens(usage):
    """Input + output only (cache traffic excluded)."""
    return _int(usage.get("input")) + _int(usage.get("output"))


# --------------------------------------------------------------------------- Claude Code


def default_claude_projects_dir():
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config) if config else Path.home() / ".claude"
    return base / "projects"


def claude_entry_usage(entry):
    """(dedupe key, usage record) for one transcript entry carrying a usage block, else None."""
    if not isinstance(entry, dict):
        return None
    message = entry.get("message")
    if not isinstance(message, dict):
        return None
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return None
    details = usage.get("output_tokens_details")
    reasoning = details.get("thinking_tokens") if isinstance(details, dict) else 0
    record = {
        "input": _int(usage.get("input_tokens")),
        "output": _int(usage.get("output_tokens")),
        "cacheRead": _int(usage.get("cache_read_input_tokens")),
        "cacheWrite": _int(usage.get("cache_creation_input_tokens")),
        "reasoning": _int(reasoning),
        "messages": 1,
        "costUsd": 0.0,
    }
    # Entries without a message id can't be correlated, so each one counts once
    # (keyed by its own entry uuid, or its identity as a last resort).
    key = message.get("id") or entry.get("uuid") or id(entry)
    return key, record


def claude_turn_usage(transcript_path, offset):
    """Usage summed over every assistant message appended since byte `offset`.

    Deduplicated by message id. Returns None when there is no path, no offset (a resumed
    session whose turn start was never recorded must not count the whole transcript), the
    file can't be read, or no usage was found.
    """
    if not transcript_path or offset is None:
        return None
    try:
        with open(transcript_path, "r", encoding="utf-8") as handle:
            handle.seek(offset)
            new_content = handle.read()
    except (OSError, ValueError):
        return None

    by_message = {}
    for line in new_content.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        found = claude_entry_usage(entry)
        if found is not None:
            by_message[found[0]] = found[1]

    if not by_message:
        return None
    total = empty_usage()
    for record in by_message.values():
        add_usage(total, record)
    return total


def claude_tail_lines(transcript_path, tail_bytes=DEFAULT_CLAUDE_TAIL_BYTES):
    """Non-blank lines from the last `tail_bytes` of the transcript, most recent first."""
    if not transcript_path:
        return []
    try:
        path = Path(transcript_path)
        size = path.stat().st_size
        with open(path, "rb") as handle:
            if size > tail_bytes:
                handle.seek(size - tail_bytes)
            content = handle.read().decode("utf-8", errors="ignore")
    except OSError:
        return []
    return [line.strip() for line in reversed(content.splitlines()) if line.strip()]


def claude_latest_context(transcript_path, tail_bytes=DEFAULT_CLAUDE_TAIL_BYTES):
    """Context size (input + cache write + cache read) of the most recent usage entry, else None."""
    for line in claude_tail_lines(transcript_path, tail_bytes):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        found = claude_entry_usage(entry)
        if found is None:
            continue
        record = found[1]
        return record["input"] + record["cacheWrite"] + record["cacheRead"]
    return None


# --------------------------------------------------------------------------- OpenCode


def default_opencode_db_paths():
    base = Path(os.environ.get("OPENCODE_DATA_DIR") or (Path.home() / ".local" / "share" / "opencode"))
    return [base / name for name in OPENCODE_DB_NAMES]


def connect_readonly(path, timeout=0.25):
    """Read-only SQLite connection with a short busy timeout (OpenCode holds write locks mid-turn)."""
    uri = "file:" + Path(path).as_posix() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=timeout)


def opencode_message_usage(data):
    """Usage record from one OpenCode assistant message `data` object, else None."""
    if not isinstance(data, dict):
        return None
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return None
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    return {
        "input": _int(tokens.get("input")),
        "output": _int(tokens.get("output")),
        "cacheRead": _int(cache.get("read")),
        "cacheWrite": _int(cache.get("write")),
        "reasoning": _int(tokens.get("reasoning")),
        "messages": 1,
        "costUsd": _float(data.get("cost")),
    }


def opencode_model(data):
    """(providerID, "provider/model") for an OpenCode message, tolerant of missing fields."""
    model = data.get("model") if isinstance(data, dict) else None
    if not isinstance(model, dict):
        return "", "unknown"
    provider = str(model.get("providerID") or "")
    model_id = str(model.get("id") or model.get("modelID") or "unknown")
    return provider, f"{provider}/{model_id}" if provider else model_id


def opencode_latest_context(conn, session_id, limit=20):
    """Prompt size (input + cache read + cache write) of the newest assistant turn with usage.

    A turn cut short by an interrupt has no usage, so walk back up to `limit` messages.
    Returns None (not 0) when none carries usage.
    """
    try:
        rows = conn.execute(
            "SELECT data FROM session_message"
            " WHERE session_id = ? AND type = 'assistant'"
            " ORDER BY time_created DESC LIMIT ?",
            (session_id, int(limit)),
        ).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        if not row or not row[0]:
            continue
        try:
            data = json.loads(row[0])
        except (TypeError, ValueError):
            continue
        record = opencode_message_usage(data)
        if record is None:
            continue
        total = record["input"] + record["cacheRead"] + record["cacheWrite"]
        if total:
            return total
    return None


# --------------------------------------------------------------------------- estimates

_ENCODER_UNLOADED = object()
_encoder = _ENCODER_UNLOADED


def estimate_tokens(text):
    """Token estimate: tiktoken cl100k_base when installed, else ~4 chars per token."""
    global _encoder
    if not text:
        return 0
    s = str(text)
    if _encoder is _ENCODER_UNLOADED:
        try:
            import tiktoken  # optional; never required

            _encoder = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _encoder = None
    if _encoder is not None:
        try:
            return len(_encoder.encode(s, disallowed_special=()))
        except Exception:
            pass
    return max(1, len(s) // 4)


# --------------------------------------------------------------------------- window aggregation


def to_epoch(value):
    """Seconds since epoch from a datetime, ISO-8601 string (naive = UTC) or number; None if unparsable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def norm_dir(path):
    """Comparable directory spelling: separators normalised, case-folded on Windows."""
    return os.path.normcase(os.path.normpath(str(path)))


def path_within(path, norm_dirs):
    """True when `path` equals or is inside any of the pre-normalised `norm_dirs`."""
    if not path:
        return False
    candidate = norm_dir(path)
    for base in norm_dirs:
        if candidate == base or candidate.startswith(base.rstrip(os.sep) + os.sep):
            return True
    return False


def _bucket(mapping, key):
    if key not in mapping:
        mapping[key] = empty_usage()
    return mapping[key]


def _note_error(result, message):
    if len(result["errors"]) < MAX_ERRORS:
        result["errors"].append(message)


def _scan_claude(result, root, dirs, start, end, seen):
    root = Path(root)
    if not root.is_dir():
        return
    try:
        files = list(root.rglob("*.jsonl"))
    except OSError as exc:
        _note_error(result, f"claude: cannot list {root}: {exc}")
        return
    for path in files:
        try:
            if path.stat().st_mtime < start:
                continue  # last written before the window opened
            with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                lines = handle.readlines()
        except OSError as exc:
            _note_error(result, f"claude: cannot read {path}: {exc}")
            continue
        for line in lines:
            if '"usage"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or not path_within(entry.get("cwd"), dirs):
                continue
            at = to_epoch(entry.get("timestamp"))
            if at is None or at < start or at > end:
                continue
            message = entry.get("message")
            model = str(message.get("model") or "unknown") if isinstance(message, dict) else "unknown"
            if model == "<synthetic>":
                continue
            found = claude_entry_usage(entry)
            if found is None:
                continue
            key = ("claude", found[0])
            if key in seen:
                continue
            seen.add(key)
            add_usage(result["totals"], found[1])
            add_usage(_bucket(result["bySource"], "claude"), found[1])
            add_usage(_bucket(result["byModel"], f"anthropic/{model}"), found[1])


def _scan_opencode(result, db_path, dirs, start, end, seen, skip_providers):
    db_path = Path(db_path)
    if not db_path.is_file():
        return
    try:
        conn = connect_readonly(db_path)
    except (sqlite3.Error, OSError) as exc:
        _note_error(result, f"opencode: cannot open {db_path}: {exc}")
        return
    try:
        rows = conn.execute(
            "SELECT m.id, s.directory, m.data FROM session_message m"
            " JOIN session_v2 s ON s.id = m.session_id"
            " WHERE m.type = 'assistant' AND m.time_created >= ? AND m.time_created <= ?",
            (int(start * 1000), int(end * 1000)),
        ).fetchall()
    except sqlite3.Error as exc:
        _note_error(result, f"opencode: query failed on {db_path}: {exc}")
        return
    finally:
        conn.close()
    for message_id, directory, raw in rows:
        if not path_within(directory, dirs):
            continue
        key = ("opencode", message_id)
        if key in seen:
            continue
        try:
            data = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            continue
        record = opencode_message_usage(data)
        if record is None:
            continue
        seen.add(key)
        provider, model = opencode_model(data)
        if provider in skip_providers:
            result["skipped"]["opencodeClaudeBacked"] += 1
            continue
        add_usage(result["totals"], record)
        add_usage(_bucket(result["bySource"], "opencode"), record)
        add_usage(_bucket(result["byModel"], model), record)


def usage_in_window(
    dirs,
    start,
    end=None,
    *,
    sources=("claude", "opencode"),
    claude_projects_dir=None,
    opencode_db_paths=None,
    skip_opencode_providers=CLAUDE_BACKED_OPENCODE_PROVIDERS,
):
    """Token usage of every agent call made inside `dirs` (or below them) between `start` and `end`.

    `start`/`end` accept datetimes, ISO strings or epoch seconds; `end` defaults to now.
    Never raises for unreadable sources: they are listed in `errors` and the rest still counts.
    Raises ValueError only for an unusable window.
    """
    start_s = to_epoch(start)
    if start_s is None:
        raise ValueError("start must be a datetime, ISO-8601 string or epoch seconds")
    end_s = to_epoch(end) if end is not None else datetime.now(timezone.utc).timestamp()
    if end_s is None:
        raise ValueError("end must be a datetime, ISO-8601 string or epoch seconds")
    if end_s < start_s:
        raise ValueError("end is before start")

    norm_dirs = [norm_dir(d) for d in dirs if d]
    result = {
        "schemaVersion": SCHEMA_VERSION,
        "start": _iso(start_s),
        "end": _iso(end_s),
        "dirs": [str(d) for d in dirs if d],
        "totals": empty_usage(),
        "bySource": {},
        "byModel": {},
        "skipped": {"opencodeClaudeBacked": 0},
        "errors": [],
    }
    if norm_dirs:
        seen = set()
        if "claude" in sources:
            _scan_claude(result, claude_projects_dir or default_claude_projects_dir(), norm_dirs, start_s, end_s, seen)
        if "opencode" in sources:
            skip = frozenset(skip_opencode_providers or ()) if "claude" in sources else frozenset()
            dbs = opencode_db_paths if opencode_db_paths is not None else default_opencode_db_paths()
            for db in dbs:
                _scan_opencode(result, db, norm_dirs, start_s, end_s, seen, skip)

    result["totalTokens"] = total_tokens(result["totals"])
    result["freshTokens"] = fresh_tokens(result["totals"])
    return result