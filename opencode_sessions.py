"""Reads OpenCode's own session database for the live session list.

Unlike Claude Code and Antigravity, OpenCode has no external hook process the
widget could wire into: its plugin API runs inside OpenCode's server, and a
plugin that wrote widget-status files would be code running in the middle of
the user's sessions. Instead this module reads the SQLite database OpenCode
already writes, strictly read-only. Every failure (locking, a schema change in
a future release, a database that moved) returns no sessions rather than
raising - the widget's own hook-driven rows must never be affected.
"""

import json
import os
import sqlite3
import time
from pathlib import Path

try:
    from hooks import agent_usage  # shared with engineer-harness; see hooks/agent_usage.py
except ImportError:  # tests and hook processes put hooks/ itself on sys.path
    try:
        import agent_usage
    except ImportError:  # a missing copy only loses the context figure, never the rows
        agent_usage = None

DB_NAMES = ("opencode-local.db", "opencode.db")

# Rows older than this are hidden; same window status_store uses before it
# prunes a finished hook record.
ACTIVE_WINDOW_SECONDS = 15 * 60

# A crash or force-quit can leave time_busy newer than time_idle forever.
# Only trust "busy" while the row itself is still being touched.
RUNNING_STALE_SECONDS = 10 * 60

# get_sessions() is polled every 2s by the widget and again per request by
# the dashboard; one short-lived cache keeps those from duplicating the query.
CACHE_TTL_SECONDS = 2.0

_cache = {"at": 0.0, "rows": []}

# Lifetime totals read every session ever, and move slowly.
TOTALS_CACHE_TTL_SECONDS = 30.0
_totals_cache = {"at": 0.0, "by_db": {}}

# This provider runs Claude Code, whose own history already holds the same
# calls. Same rule as hooks/agent_usage.py.
CLAUDE_BACKED_PROVIDERS = frozenset({"claude-agent"})


def default_db_paths():
    override = os.environ.get("OPENCODE_STATUS_DB")
    if override:
        return [Path(override)]
    base = Path(
        os.environ.get("OPENCODE_DATA_DIR", Path.home() / ".local" / "share" / "opencode")
    )
    return [base / name for name in DB_NAMES]


# The desktop app keeps its tab strip in its own SQLite file, separate from
# the session database. The dev build and the release build use different
# app-data folders; either may be the one installed.
DESKTOP_APP_DIRS = ("ai.opencode.desktop.dev", "ai.opencode.desktop")


def default_desktop_state_paths():
    override = os.environ.get("OPENCODE_DESKTOP_STATE_DB")
    if override:
        return [Path(override)]
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    return [Path(appdata) / name / "drafts.sqlite" for name in DESKTOP_APP_DIRS]


def _read_desktop_tabs(path):
    """(open, known) session-id sets from one desktop state file, or None.

    session_v2 has no "tab closed" column - closing a tab only touches the
    desktop app's own state, and OpenCode even bumps time_updated on old
    sessions when it loads them, so the 15-minute window alone kept closed
    tabs on screen. "known" is every session the desktop app has shown
    (open tabs, its recently-closed list, and per-session prompt drafts): a
    session it knows but has no open tab for was closed. A session it has
    never shown (a TUI or CLI run) is left to the time window as before."""
    if not path.exists():
        return None
    try:
        conn = _connect(path)
    except (sqlite3.Error, OSError):
        return None
    open_ids = set()
    known = set()
    try:
        rows = conn.execute(
            "SELECT key, value FROM state"
            " WHERE name LIKE 'opencode.window.%' AND key IN ('tabs', 'tabs.closed')"
        ).fetchall()
        for key, value in rows:
            try:
                data = json.loads(value)
            except (TypeError, ValueError):
                continue
            if not isinstance(data, list):
                continue
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                tab = entry if key == "tabs" else entry.get("tab")
                if not isinstance(tab, dict):
                    continue
                session_id = tab.get("sessionId")
                if not isinstance(session_id, str) or not session_id:
                    continue
                known.add(session_id)
                if key == "tabs":
                    open_ids.add(session_id)
        try:
            for (key,) in conn.execute(
                "SELECT key FROM document WHERE key LIKE '%:session:%:prompt'"
            ):
                parts = key.split(":")
                if len(parts) >= 3 and parts[-1] == "prompt":
                    known.add(parts[-2])
        except sqlite3.Error:
            pass  # an older build without drafts still has the tab lists
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return open_ids, known


def closed_tab_session_ids(paths=None):
    """Session ids the desktop app has shown but no window still has open.
    Any read failure returns an empty set - hiding nothing is the safe miss."""
    if paths is None:
        paths = default_desktop_state_paths()
    open_ids = set()
    known = set()
    for path in paths:
        result = _read_desktop_tabs(Path(path))
        if result is None:
            continue
        open_ids |= result[0]
        known |= result[1]
    return known - open_ids


def clear_cache():
    _cache["at"] = 0.0
    _cache["rows"] = []
    _totals_cache["at"] = 0.0
    _totals_cache["by_db"] = {}


def _connect(path):
    # Read-only + a short busy timeout: OpenCode holds write locks while it
    # streams a turn, and blocking the widget's GUI thread on that is worse
    # than showing the previous poll's rows.
    uri = "file:" + path.as_posix() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=0.25)


def _project_label(directory):
    if not directory:
        return "OpenCode"
    name = Path(directory).name
    return name or directory


def _model_id(raw):
    if not raw:
        return ""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    model_id = str(data.get("id") or "")
    # Provider-namespaced ids ("deepseek/deepseek-v4.1-flash") read better in
    # the row pill without the provider prefix the tooltip already implies,
    # and a trailing build number is release noise the pill can't afford.
    model_id = model_id.rsplit("/", 1)[-1]
    name, _, build = model_id.rpartition("-")
    if name and build.isdigit() and len(build) >= 3:
        model_id = name
    return model_id


def _tool_detail(tool_name, args):
    """One line that says what the running tool is doing, in the same shape
    the hook writers use for currentToolDetail."""
    if not isinstance(args, dict):
        return ""
    for key in ("command", "cmd"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return "Running " + " ".join(value.split())[:160]
    for key in ("filePath", "path", "file"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return Path(value).name
    pattern = args.get("pattern")
    if isinstance(pattern, str) and pattern.strip():
        return pattern.strip()[:160]
    description = args.get("description")
    if isinstance(description, str) and description.strip():
        return " ".join(description.split())[:160]
    # A codemode "execute" call carries a whole script, and its first line is
    # usually a fragment like `// @input:` - noisier than the session title,
    # which the row already falls back to when the detail is empty.
    return ""


def _latest_tool(conn, session_id):
    try:
        row = conn.execute(
            "SELECT data FROM session_part"
            " WHERE session_id = ? AND type = 'tool'"
            " ORDER BY time_created DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    except sqlite3.Error:
        return "", ""
    if not row or not row[0]:
        return "", ""
    try:
        data = json.loads(row[0])
    except (TypeError, ValueError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    name = str(data.get("name") or "")
    state = data.get("state") if isinstance(data.get("state"), dict) else {}
    if state.get("status") != "running" or not name:
        return "", ""
    return name, _tool_detail(name, state.get("input"))


def _latest_context_window(conn, session_id):
    """Size of the most recent assistant turn's prompt (input + cache read +
    cache write) - the current context window, as opposed to the sum of every
    turn's prompt that session_v2's token columns accumulate.

    session_v2 only stores running totals, so the per-turn figure has to come
    from the newest assistant message that actually carries a usage block. A
    turn cut short by an interrupt has none, so walk backwards until one does
    rather than reporting 0 - the same reason the Claude hook reads the last
    usage entry from the transcript tail instead of assuming the final line.

    Returns None (not 0) when no message has usage, so the caller can leave
    the field absent instead of rendering a "0 ctx" pill."""
    if agent_usage is None:
        return None
    return agent_usage.opencode_latest_context(conn, session_id, limit=20)


def _read_db(path, now):
    sessions = []
    if not path.exists():
        return sessions
    try:
        conn = _connect(path)
    except (sqlite3.Error, OSError):
        return sessions
    try:
        cutoff_ms = int((now - ACTIVE_WINDOW_SECONDS) * 1000)
        rows = conn.execute(
            "SELECT id, title, directory, model, time_created, time_updated,"
            " time_busy, time_idle, tokens_input, tokens_output,"
            " tokens_cache_read, tokens_cache_write"
            " FROM session_v2"
            " WHERE time_updated >= ? AND parent_id IS NULL AND time_archived IS NULL"
            " ORDER BY time_updated DESC",
            (cutoff_ms,),
        ).fetchall()
        for row in rows:
            (session_id, title, directory, model, created, updated,
             busy, idle, tokens_in, tokens_out, cache_read, cache_write) = row
            updated_at = (updated or 0) / 1000.0
            busy_at = (busy or 0) / 1000.0
            idle_at = (idle or 0) / 1000.0
            running = (
                busy_at > idle_at
                and now - updated_at <= RUNNING_STALE_SECONDS
            )
            tool_name = ""
            tool_detail = ""
            if running:
                tool_name, tool_detail = _latest_tool(conn, session_id)
            context_window = _latest_context_window(conn, session_id)
            sessions.append({
                "session_id": session_id,
                "title": " ".join((title or "").split()) or "Untitled session",
                "directory": directory or "",
                "project": _project_label(directory),
                "model": _model_id(model),
                "created_at": (created or 0) / 1000.0,
                "updated_at": updated_at,
                "running": running,
                "tokens_in": int(tokens_in or 0),
                "tokens_out": int(tokens_out or 0),
                "context_tokens": int(tokens_in or 0) + int(cache_read or 0) + int(cache_write or 0),
                "context_window": int(context_window or 0),
                "current_tool": tool_name,
                "current_tool_detail": tool_detail,
            })
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return sessions


def query_sessions(db_paths=None, now=None, desktop_state_paths=None):
    """Every live OpenCode session across the databases it may be using.

    Two databases exist because the desktop app keeps its own
    (opencode-local.db) next to the shared one; either can be the one in use,
    so both are read and the newest row wins per session id.

    Sessions whose desktop-app tab was closed are dropped. The tab filter
    reads the real app-data folder only for the default call; an explicit
    db_paths without desktop_state_paths skips it, so tests against a fixture
    database never pick up the developer's open tabs."""
    now = time.time() if now is None else now
    use_default = db_paths is None
    if desktop_state_paths is None and use_default:
        desktop_state_paths = default_desktop_state_paths()
    if db_paths is None:
        if _cache["rows"] and now - _cache["at"] < CACHE_TTL_SECONDS:
            return [dict(row) for row in _cache["rows"]]
        db_paths = default_db_paths()

    merged = {}
    for path in db_paths:
        for row in _read_db(Path(path), now):
            previous = merged.get(row["session_id"])
            if previous is None or row["updated_at"] > previous["updated_at"]:
                merged[row["session_id"]] = row

    if desktop_state_paths:
        closed = closed_tab_session_ids(desktop_state_paths)
        for session_id in closed:
            merged.pop(session_id, None)

    rows = sorted(merged.values(), key=lambda row: row["updated_at"], reverse=True)
    if use_default:
        _cache["at"] = now
        _cache["rows"] = rows
    return [dict(row) for row in rows]


def _is_claude_backed(raw_model):
    try:
        data = json.loads(raw_model or "")
    except (TypeError, ValueError):
        return False
    return isinstance(data, dict) and data.get("providerID") in CLAUDE_BACKED_PROVIDERS


def _tokens_since(conn, start):
    """{session_id: tokens} spent from `start` on. session_v2 keeps only running
    totals, so this adds up the messages. The + stops SQLite from walking through
    all of them in session order instead of using the index on their time.
    Empty when they can't be read: that must not cost the lifetime totals."""
    try:
        return dict(conn.execute(
            "SELECT session_id, SUM(COALESCE(json_extract(data, '$.tokens.input'), 0)"
            " + COALESCE(json_extract(data, '$.tokens.output'), 0))"
            " FROM session_message WHERE time_created >= ? AND type = 'assistant' GROUP BY +session_id",
            (int(start * 1000),),
        ).fetchall())
    except sqlite3.Error:
        return {}


def _whole(value):
    """A count from someone else's database, which can hold anything."""
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _start_of_day(now):
    day = time.localtime(now)
    return time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1))


def _read_totals(path, now):
    """{session_id: row} for every session in one database, or None if it
    could not be read. A missing database is simply empty."""
    if not path.exists():
        return {}
    try:
        conn = _connect(path)
    except (sqlite3.Error, OSError):
        return None
    try:
        rows = conn.execute(
            "SELECT id, directory, model, time_updated, tokens_input, tokens_output"
            " FROM session_v2"
        ).fetchall()
        today = _tokens_since(conn, _start_of_day(now))
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return {
        session_id: {
            "directory": directory,
            "tokens": _whole(tokens_in) + _whole(tokens_out),
            "today": _whole(today.get(session_id)),
            "updated_at": (updated or 0) / 1000.0,
        }
        for session_id, directory, model, updated, tokens_in, tokens_out in rows
        if directory and not _is_claude_backed(model)
    }


def query_token_totals(db_paths=None, now=None):
    """Lifetime and today's tokens for every OpenCode session, as directory /
    tokens / today / updated_at rows.

    query_sessions() cannot answer this: it only returns sessions touched in
    the last 15 minutes, so a total built on it shrinks whenever one goes
    quiet. Subagent and archived sessions count here - their tokens were
    spent. A database that is locked keeps its previous rows, for the same
    reason a total must not dip."""
    now = time.time() if now is None else now
    use_default = db_paths is None
    paths = default_db_paths() if use_default else [Path(p) for p in db_paths]
    previous = _totals_cache["by_db"]
    fresh = now - _totals_cache["at"] < TOTALS_CACHE_TTL_SECONDS
    if use_default and fresh and set(previous) == set(paths):
        by_db = previous
    else:
        by_db = {}
        for path in paths:
            rows = _read_totals(path, now)
            if rows is None:
                rows = previous.get(path, {})
                # Kept from before midnight, "today" means yesterday.
                if _totals_cache["at"] < _start_of_day(now):
                    rows = {key: {**row, "today": 0} for key, row in rows.items()}
            by_db[path] = rows
        if use_default:
            _totals_cache["at"] = now
            _totals_cache["by_db"] = by_db

    merged = {}
    for rows in by_db.values():
        for session_id, row in rows.items():
            known = merged.get(session_id)
            if known is None or row["updated_at"] > known["updated_at"]:
                merged[session_id] = row
    return [dict(row) for row in merged.values()]
