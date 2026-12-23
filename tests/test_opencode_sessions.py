"""Tests for the OpenCode session reader (opencode_sessions.py)."""

import json
import sqlite3
import time

import pytest

import opencode_sessions


SCHEMA = """
CREATE TABLE session_v2 (
    id TEXT PRIMARY KEY,
    title TEXT,
    directory TEXT,
    model TEXT,
    parent_id TEXT,
    time_created INTEGER,
    time_updated INTEGER,
    time_busy INTEGER,
    time_idle INTEGER,
    time_archived INTEGER,
    tokens_input INTEGER,
    tokens_output INTEGER,
    tokens_cache_read INTEGER,
    tokens_cache_write INTEGER
);
CREATE TABLE session_part (
    message_id TEXT,
    session_id TEXT,
    ordinal INTEGER,
    type TEXT,
    call_id TEXT,
    time_created INTEGER,
    time_updated INTEGER,
    data TEXT
);
CREATE TABLE session_message (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    type TEXT,
    seq INTEGER,
    time_created INTEGER,
    time_updated INTEGER,
    data TEXT
);
"""


def make_db(tmp_path, name="opencode.db"):
    path = tmp_path / name
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return path


def add_session(path, session_id, *, title="Fix login", directory="C:/x/widget",
                model="deepseek/deepseek-v4.1-flash", created=None, updated=None,
                busy=None, idle=None, parent_id=None, archived=None,
                tokens_in=1200, tokens_out=80, cache_read=900, cache_write=0):
    now_ms = int(time.time() * 1000)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            session_id,
            title,
            directory,
            json.dumps({"id": model, "providerID": "aicredits"}),
            parent_id,
            created or now_ms - 60000,
            updated or now_ms - 5000,
            busy,
            idle,
            archived,
            tokens_in,
            tokens_out,
            cache_read,
            cache_write,
        ),
    )
    conn.commit()
    conn.close()


def add_tool(path, session_id, name, status="running", args=None, when=None):
    now_ms = int(time.time() * 1000)
    data = {"type": "tool", "name": name, "state": {"status": status, "input": args or {}}}
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
        ("msg_1", session_id, 0, "tool", "call_1", when or now_ms - 1000,
         when or now_ms - 1000, json.dumps(data)),
    )
    conn.commit()
    conn.close()


def add_message(path, session_id, *, type="assistant", when=None, tokens=None, msg_id=None):
    """Appends a row to session_message. tokens=None writes an assistant row
    with no usage block (an interrupted turn)."""
    now_ms = int(time.time() * 1000)
    when = when or now_ms - 2000
    data = {"type": type}
    if tokens is not None:
        data["tokens"] = tokens
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
        (msg_id or ("msg_%d" % when), session_id, type, when, when, when, json.dumps(data)),
    )
    conn.commit()
    conn.close()


def query(path, now=None):
    return opencode_sessions.query_sessions([path], now=now)


def test_running_session_with_tool(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", busy=int(now * 1000) - 4000, idle=int(now * 1000) - 9000)
    add_tool(path, "ses_1", "bash", args={"command": "pytest -q"})

    rows = query(path)

    assert len(rows) == 1
    row = rows[0]
    assert row["session_id"] == "ses_1"
    assert row["running"] is True
    assert row["current_tool"] == "bash"
    assert row["current_tool_detail"] == "Running pytest -q"
    assert row["project"] == "widget"
    assert row["model"] == "deepseek-v4.1-flash"
    assert row["context_tokens"] == 2100


def test_idle_when_idle_time_is_newer(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", busy=int(now * 1000) - 9000, idle=int(now * 1000) - 4000)
    add_tool(path, "ses_1", "read")

    rows = query(path)

    assert rows[0]["running"] is False
    assert rows[0]["current_tool"] == ""


def test_completed_tool_is_not_current(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", busy=int(now * 1000) - 4000, idle=int(now * 1000) - 9000)
    add_tool(path, "ses_1", "edit", status="completed", args={"filePath": "C:/x/app.py"})

    assert query(path)[0]["current_tool"] == ""


def test_stale_busy_timestamp_is_idle(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    stale = int(now * 1000) - (opencode_sessions.RUNNING_STALE_SECONDS + 60) * 1000
    add_session(path, "ses_1", updated=stale, busy=stale + 1000, idle=stale)

    assert query(path)[0]["running"] is False


def test_old_child_and_archived_sessions_are_skipped(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    old = int((now - opencode_sessions.ACTIVE_WINDOW_SECONDS - 60) * 1000)
    add_session(path, "ses_old", updated=old)
    add_session(path, "ses_child", parent_id="ses_parent")
    add_session(path, "ses_archived", archived=int(now * 1000))

    assert query(path) == []


def test_newest_row_wins_across_databases(tmp_path):
    first = make_db(tmp_path, "a.db")
    second = make_db(tmp_path, "b.db")
    now = time.time()
    add_session(first, "ses_1", title="old title", updated=int(now * 1000) - 8000)
    add_session(second, "ses_1", title="new title", updated=int(now * 1000) - 1000)

    rows = opencode_sessions.query_sessions([first, second])

    assert len(rows) == 1
    assert rows[0]["title"] == "new title"


def test_missing_or_unreadable_database_yields_nothing(tmp_path):
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"not a database")

    assert opencode_sessions.query_sessions([tmp_path / "nope.db"]) == []
    assert opencode_sessions.query_sessions([broken]) == []


def test_env_override_points_at_one_database(tmp_path, monkeypatch):
    path = make_db(tmp_path, "custom.db")
    monkeypatch.setenv("OPENCODE_STATUS_DB", str(path))

    assert opencode_sessions.default_db_paths() == [path]


def test_tool_detail_falls_back_to_path_and_description(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", busy=int(now * 1000) - 4000, idle=int(now * 1000) - 9000)
    add_tool(path, "ses_1", "edit", args={"filePath": "C:/x/widget/ui/app.py"})

    assert query(path)[0]["current_tool_detail"] == "app.py"


def test_code_only_detail_is_left_to_the_session_title(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", busy=int(now * 1000) - 4000, idle=int(now * 1000) - 9000)
    add_tool(path, "ses_1", "execute", args={"code": "// @input: x <<'END'\nprint(1)"})

    row = query(path)[0]
    assert row["current_tool"] == "execute"
    assert row["current_tool_detail"] == ""


def test_build_number_is_stripped_from_model(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(
        path, "ses_1", model="deepseek/deepseek-v4.1-flash-1017",
        busy=int(now * 1000) - 4000, idle=int(now * 1000) - 9000,
    )

    assert query(path)[0]["model"] == "deepseek-v4.1-flash"


def test_untitled_session_gets_a_label(tmp_path):
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", title="", busy=int(now * 1000) - 4000, idle=int(now * 1000) - 9000)

    assert query(path)[0]["title"] == "Untitled session"


def test_context_window_is_latest_turn_not_running_total(tmp_path):
    # session_v2's token columns are cumulative (11M here); the window must
    # come from the newest assistant message's usage instead.
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1", tokens_in=3_000_000, cache_read=8_000_000)
    add_message(path, "ses_1", when=int(now * 1000) - 9000,
                tokens={"input": 1000, "cache": {"read": 50000, "write": 0}},
                msg_id="msg_old")
    add_message(path, "ses_1", when=int(now * 1000) - 1000,
                tokens={"input": 5000, "cache": {"read": 100000, "write": 2000}},
                msg_id="msg_new")

    row = query(path)[0]

    assert row["context_tokens"] == 11_000_000
    assert row["context_window"] == 107_000


def test_context_window_skips_usage_less_recent_turn(tmp_path):
    # A turn cut short carries no tokens; fall back to the newest one that has
    # usage rather than reporting 0.
    path = make_db(tmp_path)
    now = time.time()
    add_session(path, "ses_1")
    add_message(path, "ses_1", when=int(now * 1000) - 5000,
                tokens={"input": 4000, "cache": {"read": 60000, "write": 0}},
                msg_id="msg_ok")
    add_message(path, "ses_1", when=int(now * 1000) - 1000, tokens=None,
                msg_id="msg_interrupted")

    assert query(path)[0]["context_window"] == 64_000


def test_context_window_zero_when_no_usage_at_all(tmp_path):
    path = make_db(tmp_path)
    add_session(path, "ses_1")
    add_message(path, "ses_1", tokens=None)

    assert query(path)[0]["context_window"] == 0


def test_context_window_survives_reshape(tmp_path):
    # No session_message table at all - must not raise into the row list.
    path = make_db(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE session_message")
    conn.commit()
    conn.close()
    add_session(path, "ses_1")

    row = query(path)[0]
    assert row["context_window"] == 0

def make_desktop_state(tmp_path, open_ids=(), closed_ids=(), drafts=(), name="drafts.sqlite"):
    """A desktop-app state file shaped like the real drafts.sqlite."""
    path = tmp_path / name
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE state (name TEXT, key TEXT, value TEXT, updated_at INTEGER,"
        " PRIMARY KEY (name, key));"
        "CREATE TABLE document (key TEXT PRIMARY KEY, value TEXT);"
    )
    window = "opencode.window.abc.dat"
    tabs = [{"type": "session", "server": "sidecar", "sessionId": s} for s in open_ids]
    closed = [{"tab": {"type": "session", "server": "sidecar", "sessionId": s},
               "index": 0, "info": {}, "closed": 1} for s in closed_ids]
    conn.execute("INSERT INTO state VALUES (?,?,?,?)", (window, "tabs", json.dumps(tabs), 1))
    conn.execute("INSERT INTO state VALUES (?,?,?,?)", (window, "tabs.closed", json.dumps(closed), 1))
    for session_id in drafts:
        conn.execute("INSERT INTO document VALUES (?,?)",
                     ("opencode.workspace.x.dat:session:%s:prompt" % session_id, "{}"))
    conn.commit()
    conn.close()
    return path


def test_closed_desktop_tab_is_hidden(tmp_path):
    path = make_db(tmp_path)
    add_session(path, "ses_open")
    add_session(path, "ses_closed")
    add_session(path, "ses_drafted")
    add_session(path, "ses_tui")
    state = make_desktop_state(tmp_path, open_ids=["ses_open"], closed_ids=["ses_closed"],
                               drafts=["ses_drafted", "ses_open"])

    rows = opencode_sessions.query_sessions([path], desktop_state_paths=[state])

    # Closed and draft-only (shown once, tab gone) are hidden; a session the
    # desktop app never showed (TUI/CLI) still follows the time window.
    assert {row["session_id"] for row in rows} == {"ses_open", "ses_tui"}


def test_reopened_tab_wins_over_closed_list(tmp_path):
    path = make_db(tmp_path)
    add_session(path, "ses_1")
    state = make_desktop_state(tmp_path, open_ids=["ses_1"], closed_ids=["ses_1"])

    rows = opencode_sessions.query_sessions([path], desktop_state_paths=[state])

    assert [row["session_id"] for row in rows] == ["ses_1"]


def test_unreadable_desktop_state_hides_nothing(tmp_path):
    path = make_db(tmp_path)
    add_session(path, "ses_1")
    broken = tmp_path / "drafts.sqlite"
    broken.write_bytes(b"not a database")

    rows = opencode_sessions.query_sessions(
        [path], desktop_state_paths=[broken, tmp_path / "missing.sqlite"])

    assert [row["session_id"] for row in rows] == ["ses_1"]


def test_explicit_db_paths_skip_real_desktop_state(tmp_path, monkeypatch):
    path = make_db(tmp_path)
    add_session(path, "ses_1")
    state = make_desktop_state(tmp_path, closed_ids=["ses_1"])
    monkeypatch.setenv("OPENCODE_DESKTOP_STATE_DB", str(state))

    assert [row["session_id"] for row in query(path)] == ["ses_1"]
    assert opencode_sessions.default_desktop_state_paths() == [state]
