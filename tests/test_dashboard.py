"""Unit and integration tests for Rafiq Mission Control FastAPI backend."""

import base64
import csv
from datetime import datetime, timezone
import json
import tempfile
import time
import pytest
from fastapi.testclient import TestClient

import status_store
from companion.brain import memory
from companion.dashboard import server as server_module
from companion.dashboard.server import create_app
from companion.health.sensor import health_manager


TEST_PORT = 8765
TEST_TOKEN = "test-token-for-dashboard"
BASE_URL = f"http://127.0.0.1:{TEST_PORT}"


@pytest.fixture
def test_env(tmp_path, monkeypatch):
    """Provides isolated SQLite, status directory, and history CSV for dashboard tests."""
    temp_db = tmp_path / "test_dashboard.db"
    memory.init_db(db_path=temp_db)
    monkeypatch.setattr(memory, "DB_PATH", temp_db)

    test_status_dir = tmp_path / "status"
    test_status_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(status_store, "STATUS_DIR", test_status_dir)

    test_history_csv = tmp_path / "history.csv"
    monkeypatch.setattr(status_store, "HISTORY_CSV_PATH", test_history_csv)

    app = create_app(port=TEST_PORT, token=TEST_TOKEN)
    # The guard rejects any Host but 127.0.0.1/localhost:<port> and any /api
    # call without the per-launch token, so the default client speaks as the
    # legit Mission Control page would.
    client = TestClient(app, base_url=BASE_URL, headers={"X-Rafiq-Token": TEST_TOKEN})
    return {
        "app": app,
        "client": client,
        "db": temp_db,
        "status_dir": test_status_dir,
        "history_csv": test_history_csv,
    }


def test_ping_and_index(test_env):
    client = test_env["client"]

    # Test ping
    r = client.get("/api/ping")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["service"] == "rafiq-mission-control"
    # Lets app_window.py notice a daemon running older code than its own.
    from companion.dashboard import server as server_module

    assert data["source"] == server_module.SOURCE_HASH

    # Test index HTML
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "Workspace Console" in r_index.text
    assert "<!DOCTYPE html>" in r_index.text


def test_health_vitals_and_water(test_env):
    client = test_env["client"]

    # Read health payload
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert "vitals" in data
    assert "sleep_history" in data
    assert "fatigue_history" in data

    # Log water
    initial_water = health_manager.ergonomics.water_count
    rw = client.post("/api/health/water")
    assert rw.status_code == 200
    assert rw.json()["water_count"] == initial_water + 1


def test_fatigue_logging(test_env):
    client = test_env["client"]

    # Valid score
    rf = client.post("/api/health/fatigue", json={"score": 7})
    assert rf.status_code == 200
    assert rf.json() == {"ok": True, "score": 7}

    # Verify present in health endpoint
    rh = client.get("/api/health")
    scores = [item["score"] for item in rh.json()["fatigue_history"]]
    assert 7 in scores

    # Invalid scores
    r_high = client.post("/api/health/fatigue", json={"score": 11})
    assert r_high.status_code == 422
    r_low = client.post("/api/health/fatigue", json={"score": 0})
    assert r_low.status_code == 422


def test_memory_facts_crud(test_env):
    client = test_env["client"]

    # Initial memory state
    rm = client.get("/api/memory")
    assert rm.status_code == 200
    data = rm.json()
    assert "dna" in data
    assert "profile" in data
    assert "workspaces" in data
    assert "facts" in data

    # Add a learned fact
    rf = client.post("/api/memory/facts", json={"category": "testing", "fact": "Prefers pytest over unittest"})
    assert rf.status_code == 200
    assert rf.json() == {"ok": True}

    # Verify fact exists
    rm2 = client.get("/api/memory")
    facts = rm2.json()["facts"]
    created = next((f for f in facts if f["fact"] == "Prefers pytest over unittest"), None)
    assert created is not None
    assert created["category"] == "testing"
    assert "id" in created

    # Delete fact
    fact_id = created["id"]
    rd = client.delete(f"/api/memory/facts/{fact_id}")
    assert rd.status_code == 200
    assert rd.json() == {"ok": True}

    # Verify fact was removed
    rm3 = client.get("/api/memory")
    remaining = [f for f in rm3.json()["facts"] if f["id"] == fact_id]
    assert len(remaining) == 0

    # Delete non-existent fact -> 404
    rd_none = client.delete("/api/memory/facts/999999")
    assert rd_none.status_code == 404


def test_snapshot_and_sessions(test_env):
    client = test_env["client"]

    # Snapshot endpoint
    r = client.get("/api/snapshot")
    assert r.status_code == 200
    snap = r.json()
    assert "time" in snap
    assert "sessions" in snap
    assert "vitals" in snap

    # Sessions endpoint (empty directory)
    rs = client.get("/api/sessions")
    assert rs.status_code == 200
    assert isinstance(rs.json(), list)


def test_permission_endpoint(test_env):
    client = test_env["client"]
    status_dir = test_env["status_dir"]

    # Session not found -> 404
    r = client.post("/api/sessions/nonexistent/permission", json={"decision": "allow"})
    assert r.status_code == 404

    # Invalid decision -> 400
    r_bad = client.post("/api/sessions/s1/permission", json={"decision": "maybe"})
    assert r_bad.status_code == 400

    # Create mock Antigravity session waiting for permission
    session_file = status_dir / "sess_perm_test.json"
    session_data = {
        "sessionId": "perm_test_123",
        "tool": "antigravity",
        "status": "permission",
        "project": "widget",
        "currentTool": "run_command",
        "currentToolDetail": "pytest tests/",
        "alert": "Permission required",
        "alertChoices": ["allow", "deny"],
        "permRequestId": "a1a1a1a1a1a1a1a1",
        "updatedAt": time.time(),
    }
    session_file.write_text(json.dumps(session_data), encoding="utf-8")

    # Send allow permission, bound to the prompt the page showed
    shown = next(s for s in client.get("/api/sessions").json() if s["id"] == "perm_test_123")
    r_allow = client.post(
        "/api/sessions/perm_test_123/permission",
        json={"decision": "allow", "prompt_id": shown["prompt_id"]},
    )
    assert r_allow.status_code == 200
    assert r_allow.json() == {"ok": True, "decision": "allow"}

    # Verify response file was written to status directory
    resp_file = status_dir / "_perm_response_perm_test_123_a1a1a1a1a1a1a1a1.json"
    assert resp_file.exists()
    resp_content = json.loads(resp_file.read_text(encoding="utf-8"))
    assert resp_content["decision"] == "allow"
    assert resp_content["requestId"] == "a1a1a1a1a1a1a1a1"


def test_history_aggregation(test_env):
    client = test_env["client"]
    csv_file = test_env["history_csv"]

    # Write mock history CSV entries
    now_str = datetime.now().isoformat()
    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["timestamp", "duration_seconds", "tokens_in", "tokens_out", "project"])
        writer.writeheader()
        writer.writerow({
            "timestamp": now_str,
            "duration_seconds": "120",
            "tokens_in": "1000",
            "tokens_out": "500",
            "project": "widget",
        })
        writer.writerow({
            "timestamp": now_str,
            "duration_seconds": "60",
            "tokens_in": "200",
            "tokens_out": "100",
            "project": "widget",
        })

    r = client.get("/api/history?days=7")
    assert r.status_code == 200
    hist = r.json()
    assert "daily" in hist
    assert "top_projects" in hist

    # Verify top project
    assert len(hist["top_projects"]) > 0
    assert hist["top_projects"][0]["project"] == "widget"
    assert hist["top_projects"][0]["prompts"] == 2

    # Verify today's aggregated minutes: (120 + 60) / 60 = 3.0
    today_str = datetime.now().date().isoformat()
    today_bucket = next((b for b in hist["daily"] if b["date"] == today_str), None)
    assert today_bucket is not None
    assert today_bucket["prompts"] == 2
    assert today_bucket["minutes"] == 3.0
    assert today_bucket["tokens"] == 1800


def test_openrouter_endpoint(test_env, monkeypatch):
    import openrouter_credits
    monkeypatch.setattr(
        openrouter_credits,
        "get_credits",
        lambda force=False: {
            "status": "ok",
            "remaining": 1.02,
            "total_credits": 10.0,
            "total_usage": 8.98,
            "formatted": "$1.02",
            "tier": "warn",
        },
    )
    client = test_env["client"]
    r = client.get("/api/openrouter")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["formatted"] == "$1.02"

    # Verify snapshot also includes openrouter data
    r_snap = client.get("/api/snapshot")
    assert r_snap.status_code == 200
    snap = r_snap.json()
    assert "openrouter" in snap
    assert snap["openrouter"]["formatted"] == "$1.02"


# --- Request guard: Host allow-list, per-launch token, Origin check ----------

def test_index_injects_token_and_forbids_framing(test_env):
    r = test_env["client"].get("/")
    assert r.status_code == 200
    assert TEST_TOKEN in r.text
    assert "__RAFIQ_TOKEN__" not in r.text
    assert "__RAFIQ_FACE__" not in r.text
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_header_face_is_the_rendered_avatar(tmp_path, monkeypatch):
    """The header art is inlined, not linked.

    An <img> cannot send the X-Rafiq-Token header, and the only path allowed
    to carry the token in a query string is /api/events - so serving the face
    as a route would have meant widening that. A data URI keeps the header
    authenticated-by-omission instead.
    """
    png = b"\x89PNG\r\n\x1a\n" + b"payload"
    face = tmp_path / "rafiq-head.png"
    face.write_bytes(png)
    monkeypatch.setattr(server_module, "HEAD_FACE_PATH", face)

    markup = server_module._face_markup()
    assert '<img class="face" src="data:image/png;base64,' in markup
    encoded = markup.split("base64,", 1)[1].split('"', 1)[0]
    assert base64.b64decode(encoded) == png


def test_header_face_falls_back_when_the_png_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(server_module, "HEAD_FACE_PATH", tmp_path / "absent.png")
    assert server_module._face_markup() == server_module.FACE_FALLBACK


@pytest.mark.parametrize("host", [
    "evil.example:8765",        # DNS rebinding: attacker hostname -> 127.0.0.1
    "127.0.0.1:9999",           # wrong port
    "127.0.0.1",                # port missing
    "localhost.evil.example:8765",
])
def test_rejects_foreign_host_even_for_index(test_env, host):
    client = test_env["client"]
    for path in ("/", "/api/ping", "/api/snapshot"):
        r = client.get(path, headers={"Host": host})
        assert r.status_code == 403
        assert TEST_TOKEN not in r.text


def test_localhost_host_is_allowed(test_env):
    r = test_env["client"].get("/api/snapshot", headers={"Host": f"localhost:{TEST_PORT}"})
    assert r.status_code == 200


def test_api_requires_token(test_env):
    anonymous = TestClient(test_env["app"], base_url=BASE_URL)
    assert anonymous.get("/api/ping").status_code == 200  # liveness probe stays open
    for method, path in (
        ("GET", "/api/snapshot"),
        ("GET", "/api/sessions"),
        ("GET", "/api/events"),
        ("GET", "/api/memory"),
        ("GET", "/api/openrouter"),
        ("POST", "/api/health/water"),
        ("POST", "/api/sessions/x/permission"),
        ("POST", "/api/sessions/x/focus"),
        ("DELETE", "/api/memory/facts/1"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
    ):
        assert anonymous.request(method, path).status_code == 401, path
        wrong = anonymous.request(method, path, headers={"X-Rafiq-Token": "nope"})
        assert wrong.status_code == 401, path


def test_query_token_only_accepted_for_event_stream(test_env):
    anonymous = TestClient(test_env["app"], base_url=BASE_URL)
    assert anonymous.get(f"/api/snapshot?token={TEST_TOKEN}").status_code == 401
    assert anonymous.get("/api/events?token=wrong").status_code == 401

    # A correct query token on /api/events passes the guard (checked directly:
    # the stream itself never ends under TestClient).
    from companion.dashboard.server import LocalOnlyGuard
    guard = LocalOnlyGuard(None, TEST_PORT, TEST_TOKEN)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/events",
        "query_string": f"token={TEST_TOKEN}".encode(),
        "headers": [(b"host", f"127.0.0.1:{TEST_PORT}".encode())],
    }
    assert guard.check(scope) is None


def test_rejects_duplicate_host_headers():
    from companion.dashboard.server import LocalOnlyGuard
    guard = LocalOnlyGuard(None, TEST_PORT, TEST_TOKEN)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"host", f"127.0.0.1:{TEST_PORT}".encode()), (b"host", b"evil.example")],
    }
    assert guard.check(scope)[0] == 403


def test_rejects_foreign_origin_on_state_change(test_env):
    client = test_env["client"]
    for origin in ("http://evil.example", "null", f"http://127.0.0.1:{TEST_PORT}.evil.example"):
        r = client.post("/api/health/water", headers={"Origin": origin})
        assert r.status_code == 403, origin
        r = client.post("/api/sessions/s1/permission", json={"decision": "allow"}, headers={"Origin": origin})
        assert r.status_code == 403, origin
    # Same-origin requests from the real page are fine.
    ok = client.post("/api/health/water", headers={"Origin": BASE_URL})
    assert ok.status_code == 200


def test_legit_flow_approves_antigravity_prompt(test_env):
    client = test_env["client"]
    status_dir = test_env["status_dir"]
    (status_dir / "agy.json").write_text(json.dumps({
        "sessionId": "agy-1",
        "tool": "antigravity",
        "status": "permission",
        "project": "widget",
        "alertChoices": ["allow", "deny"],
        "permRequestId": "1111111111111111",
        "updatedAt": time.time(),
    }), encoding="utf-8")

    page = client.get("/")
    assert TEST_TOKEN in page.text
    shown = next(s for s in client.get("/api/sessions").json() if s["id"] == "agy-1")
    r = client.post(
        "/api/sessions/agy-1/permission",
        json={"decision": "deny", "prompt_id": shown["prompt_id"]},
        headers={"Origin": BASE_URL},
    )
    assert r.status_code == 200
    written = json.loads((status_dir / "_perm_response_agy-1_1111111111111111.json").read_text(encoding="utf-8"))
    assert written == {"decision": "deny", "requestId": "1111111111111111"}


def _refuse_processes(monkeypatch):
    import permission_delivery

    def _refuse(*args, **kwargs):
        raise AssertionError(f"dashboard approval started a process: {args!r}")

    monkeypatch.setattr(permission_delivery.subprocess, "run", _refuse)
    monkeypatch.setattr(permission_delivery.subprocess, "Popen", _refuse)


def test_claude_prompt_without_request_id_cannot_be_approved_or_typed(test_env, monkeypatch):
    # Old hook install / widget down when the prompt fired: no hook waits for
    # a response file, and the dashboard must not fall back to typing.
    _refuse_processes(monkeypatch)
    status_dir = test_env["status_dir"]
    (status_dir / "cc.json").write_text(json.dumps({
        "sessionId": "cc-1",
        "tool": "claude",
        "status": "permission",
        "project": "widget",
        "shellPid": 4242,
        "updatedAt": time.time(),
    }), encoding="utf-8")
    client = test_env["client"]
    shown = next(s for s in client.get("/api/sessions").json() if s["id"] == "cc-1")
    assert shown["can_approve"] is False
    r = client.post("/api/sessions/cc-1/permission", json={"decision": "allow", "prompt_id": shown["prompt_id"]})
    assert r.status_code == 409
    assert "terminal" in r.json()["detail"]
    assert not list(status_dir.glob("_perm_response_*"))


def test_claude_prompt_with_request_id_answers_the_hook(test_env, monkeypatch):
    import threading

    import widget_status as ws

    _refuse_processes(monkeypatch)
    status_dir = test_env["status_dir"]
    monkeypatch.setattr(ws, "STATUS_DIR", status_dir)
    monkeypatch.setattr(ws, "widget_is_running", lambda: True)
    request_id = "c" * 32
    (status_dir / "cc.json").write_text(json.dumps({
        "sessionId": "cc-2", "tool": "claude", "status": "permission", "project": "widget",
        "alertChoices": ["allow", "deny"], "permRequestId": request_id, "updatedAt": time.time(),
    }), encoding="utf-8")
    found = {}
    waiter = threading.Thread(
        target=lambda: found.update(d=ws.wait_for_permission_response("cc-2", request_id, 3, ["allow", "deny"])),
        daemon=True,
    )
    waiter.start()

    client = test_env["client"]
    shown = next(s for s in client.get("/api/sessions").json() if s["id"] == "cc-2")
    assert shown["can_approve"] is True
    r = client.post("/api/sessions/cc-2/permission", json={"decision": "deny", "prompt_id": shown["prompt_id"]})
    waiter.join(5)
    assert r.status_code == 200
    assert found["d"] == "deny"


def test_expired_claude_request_reports_terminal(test_env, monkeypatch):
    import permission_delivery

    _refuse_processes(monkeypatch)
    monkeypatch.setattr(permission_delivery, "CLAUDE_ACK_TIMEOUT_SECONDS", 0.1)
    status_dir = test_env["status_dir"]
    (status_dir / "cc.json").write_text(json.dumps({
        "sessionId": "cc-3", "tool": "claude", "status": "permission", "project": "widget", "alertFull": "Bash: ls",
        "alertChoices": ["allow", "deny"], "permRequestId": "d" * 32, "updatedAt": time.time(),
    }), encoding="utf-8")
    client = test_env["client"]
    shown = next(s for s in client.get("/api/sessions").json() if s["id"] == "cc-3")
    r = client.post("/api/sessions/cc-3/permission", json={"decision": "allow", "prompt_id": shown["prompt_id"]})
    assert r.status_code == 409
    assert "EXPIRED" in r.json()["detail"]


def test_focus_endpoint_only_focuses(test_env, monkeypatch):
    import permission_delivery

    focused = []
    monkeypatch.setattr(permission_delivery, "focus_terminal", lambda s: focused.append(s.session_id) or True)
    status_dir = test_env["status_dir"]
    (status_dir / "cc.json").write_text(json.dumps({
        "sessionId": "cc-4", "tool": "claude", "status": "permission", "project": "widget",
        "shellPid": 4242, "updatedAt": time.time(),
    }), encoding="utf-8")
    client = test_env["client"]
    assert client.post("/api/sessions/nope/focus").status_code == 404
    assert client.post("/api/sessions/cc-4/focus").status_code == 200
    assert focused == ["cc-4"]


def test_index_does_not_interpolate_raw_values_into_markup():
    from companion.dashboard.server import STATIC_DIR

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'class="session ${s.status}"' not in html
    assert 'class="pill ${s.status}"' not in html
    assert "deleteFact(${f.id})" not in html
    assert "statusClassFor(s.status)" in html


def test_stale_page_cannot_approve_newer_prompt(test_env):
    client = test_env["client"]
    status_dir = test_env["status_dir"]
    record = {
        "sessionId": "agy-2", "tool": "antigravity", "status": "permission",
        "project": "widget", "alertChoices": ["allow", "deny"],
        "permRequestId": "b" * 16, "updatedAt": time.time(),
    }
    (status_dir / "agy2.json").write_text(json.dumps(record), encoding="utf-8")
    stale = next(s for s in client.get("/api/sessions").json() if s["id"] == "agy-2")["prompt_id"]

    record["permRequestId"] = "c" * 16  # the old prompt timed out, a new one is pending
    (status_dir / "agy2.json").write_text(json.dumps(record), encoding="utf-8")

    for body in ({"decision": "allow", "prompt_id": stale}, {"decision": "allow"}):
        r = client.post("/api/sessions/agy-2/permission", json=body)
        assert r.status_code == 409
    assert not list(status_dir.glob("_perm_response_*"))


def write_pending(status_dir, session_id, **over):
    record = {
        "sessionId": session_id, "tool": "claude", "status": "permission", "project": "widget",
        "alertChoices": ["allow", "deny"], "permRequestId": "e" * 32,
        "alertFull": "Bash: ls", "updatedAt": time.time(), **over,
    }
    (status_dir / f"{session_id}.json").write_text(json.dumps(record), encoding="utf-8")


def test_a_prompt_id_only_answers_its_own_waiting_session(test_env):
    client = test_env["client"]
    status_dir = test_env["status_dir"]
    write_pending(status_dir, "one")
    write_pending(status_dir, "two")
    ids = {s["id"]: s["prompt_id"] for s in client.get("/api/sessions").json()}
    crossed = client.post("/api/sessions/two/permission", json={"decision": "allow", "prompt_id": ids["one"]})
    assert crossed.status_code == 409

    always = client.post("/api/sessions/one/permission", json={"decision": "always", "prompt_id": ids["one"]})
    assert always.status_code == 400

    write_pending(status_dir, "one", status="running")
    late = client.post("/api/sessions/one/permission", json={"decision": "allow", "prompt_id": ids["one"]})
    assert late.status_code == 409
    assert not list(status_dir.glob("_perm_response_*"))


def test_sessions_say_when_the_request_text_was_cut(test_env):
    status_dir = test_env["status_dir"]
    write_pending(status_dir, "whole")
    write_pending(status_dir, "long", alertFull="Bash: " + "x" * 1994)
    cut = {s["id"]: s["alert_cut"] for s in test_env["client"].get("/api/sessions").json()}
    assert cut == {"whole": False, "long": True}


@pytest.fixture
def todo_env(test_env, tmp_path, monkeypatch):
    # The server resolves the manager singleton; point it at the temp DB and a
    # temp notes dir so the todo.md mirror never lands in the real notes hub.
    from companion import todo as todo_module
    manager = todo_module.TodoManager(db_path=test_env["db"], notes_dir=tmp_path / "notes")
    monkeypatch.setattr(todo_module, "_todo_manager_instance", manager)
    return {**test_env, "manager": manager}


def test_todo_add_list_and_mirror(todo_env):
    client = todo_env["client"]
    r = client.post("/api/todos", json={"title": "Ship the PR", "project": "Rafiq-widget"})
    assert r.status_code == 200
    body = client.get("/api/todos").json()
    assert [t["title"] for t in body["todos"]] == ["Ship the PR"]
    assert body["summary"]["open_today"] == 1
    assert "Ship the PR" in todo_env["manager"].mirror_path().read_text(encoding="utf-8")


def test_todo_complete_star_drop(todo_env):
    client = todo_env["client"]
    a = client.post("/api/todos", json={"title": "A"}).json()["id"]
    b = client.post("/api/todos", json={"title": "B"}).json()["id"]

    assert client.post(f"/api/todos/{b}/star").status_code == 200
    assert client.get("/api/todos").json()["todos"][0]["title"] == "B"
    client.post(f"/api/todos/{b}/star")  # re-star clears it
    assert not any(t["is_must_win"] for t in client.get("/api/todos").json()["todos"])

    assert client.post(f"/api/todos/{a}/complete").status_code == 200
    assert client.post(f"/api/todos/{b}/drop").status_code == 200
    body = client.get("/api/todos").json()
    assert body["todos"] == []
    assert body["summary"]["done_today"] == 1


def test_todo_rejects_bad_input(todo_env):
    client = todo_env["client"]
    assert client.post("/api/todos", json={"title": "x", "recurrence": "hourly"}).status_code == 400
    assert client.post("/api/todos", json={"title": ""}).status_code == 422
    assert client.post("/api/todos/9999/complete").status_code == 404
    assert client.post("/api/todos/9999/star").status_code == 404


def test_todo_requires_token(todo_env):
    anonymous = TestClient(todo_env["app"], base_url=BASE_URL)
    assert anonymous.post("/api/todos", json={"title": "sneaky"}).status_code in (401, 403)
    assert todo_env["manager"].list_todos() == []


def test_index_is_served_from_the_copy_cached_at_startup(test_env, monkeypatch):
    # The daemon on the port outlives the Mission Control window, so a server
    # change only lands when the widget restarts. Re-reading index.html per
    # request meant a stale daemon served the *new* tab against routes it never
    # registered. Pin the page to the process's own copy instead.
    from companion.dashboard import server as server_module

    assert (server_module.STATIC_DIR / "index.html").read_text(encoding="utf-8") == (
        server_module.INDEX_HTML
    )
    monkeypatch.setattr(server_module, "INDEX_HTML", "<b>cached __RAFIQ_TOKEN__</b>")
    r = test_env["client"].get("/")
    assert r.text == f"<b>cached {TEST_TOKEN}</b>"
    # The file itself is untouched; only what the running process serves changed.
    assert "Workspace Console" in (server_module.STATIC_DIR / "index.html").read_text(
        encoding="utf-8"
    )


def test_app_window_flags_a_daemon_running_older_code(monkeypatch):
    from companion.dashboard import app_window
    from companion.dashboard import server as server_module

    monkeypatch.setattr(app_window, "probe_server", lambda port: None)
    assert app_window.server_is_stale(TEST_PORT) is False  # nothing listening yet

    monkeypatch.setattr(
        app_window, "probe_server", lambda port: {"ok": True, "source": server_module.SOURCE_HASH}
    )
    assert app_window.server_is_stale(TEST_PORT) is False  # our own code

    monkeypatch.setattr(app_window, "probe_server", lambda port: {"ok": True, "source": "0ldc0de"})
    assert app_window.server_is_stale(TEST_PORT) is True

    # A daemon predating the field entirely is equally stale.
    monkeypatch.setattr(app_window, "probe_server", lambda port: {"ok": True})
    assert app_window.server_is_stale(TEST_PORT) is True


@pytest.mark.parametrize("lock_pid, owner, is_killed", [(4242, 4242, True), (4242, 77, False), (0, 0, False)])
def test_only_the_widget_that_owns_the_port_is_stopped(monkeypatch, lock_pid, owner, is_killed):
    from companion.dashboard import app_window

    commands = []

    class Lock:
        def __init__(self, path):
            pass

        def getLockInfo(self):
            return (lock_pid, "host", "pythonw")

    monkeypatch.setattr(app_window, "QLockFile", Lock)
    monkeypatch.setattr(app_window, "port_owner", lambda port: owner)
    monkeypatch.setattr(app_window, "server_alive", lambda port, timeout=0.6: not commands)
    monkeypatch.setattr(app_window.subprocess, "run", lambda args, **kwargs: commands.append(args))

    assert app_window.stop_stale_daemon(TEST_PORT) is is_killed
    # Without /T: it would end a Console opened from the tray along with it.
    assert commands == ([["taskkill", "/PID", "4242", "/F"]] if is_killed else [])


def _restart_with(monkeypatch, exit_codes, answers_on_launch):
    """Runs a restart where launch N exits with exit_codes[N] (None: keeps
    running) and the service answers once answers_on_launch was started."""
    from companion.dashboard import app_window

    launches = []

    class Process:
        pid = 4242

        def __init__(self, *args, **kwargs):
            self.code = exit_codes[len(launches)]
            launches.append(args)

        def poll(self):
            return self.code

    def probe(port, timeout=0.6):
        return {"source": app_window.SOURCE_HASH} if len(launches) >= answers_on_launch else None

    # The keeper of the Rafiq in use on this PC would take over the restart.
    monkeypatch.setattr(app_window.widget_control, "keeper_is_running", lambda: False)
    monkeypatch.setattr(app_window, "stop_stale_daemon", lambda port: True)
    monkeypatch.setattr(app_window, "RESTART_WAIT_SECONDS", 0.5)
    monkeypatch.setattr(app_window, "RELAUNCH_DELAY_SECONDS", 0)
    monkeypatch.setattr(app_window, "probe_server", probe)
    monkeypatch.setattr(app_window.subprocess, "Popen", Process)
    return app_window.restart_stale_daemon(TEST_PORT), len(launches)


@pytest.mark.parametrize("exit_codes, answers_on_launch, expected", [
    ([None], 1, (True, 1)),
    ([0, None], 2, (True, 2)),  # the first one died: start it once more
    ([1, 1], 3, (False, 2)),  # never a third time
    ([None], 2, (False, 1)),  # running but silent: a second copy can't help
])
def test_a_replacement_that_dies_is_started_once_more(monkeypatch, exit_codes, answers_on_launch, expected):
    assert _restart_with(monkeypatch, exit_codes, answers_on_launch) == expected


def test_port_owner_finds_the_listening_process():
    import os
    import socket

    from companion.dashboard import app_window

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        assert app_window.port_owner(port) == os.getpid()
    assert app_window.port_owner(port) == 0


# --- Rafiq World: page, assets and data --------------------------------------

WORLD_TEST_FILES = {
    "index.html": b'<!DOCTYPE html><meta name="rafiq-token" content="__RAFIQ_TOKEN__">',
    "main.js": b"export const placeholder = '__RAFIQ_TOKEN__';",
    "style.css": b"body { margin: 0; }",
    "names.json": b'{"a": 1}',
    "island.glb": b"glTF\r\n\x00\xff",
}
WORLD_ASSET_PATHS = ("/world/main.js", "/world/style.css", "/world/names.json", "/world/island.glb")


@pytest.fixture
def world_env(test_env, monkeypatch):
    """A fixed set of World files and a stubbed model, so these tests depend on
    neither the real page nor this machine's projects."""
    monkeypatch.setattr(server_module, "WORLD_FILES", dict(WORLD_TEST_FILES))
    monkeypatch.setattr(server_module.world_sources, "get_world", lambda: {"projects": ["stub"]})
    app = create_app(port=TEST_PORT, token=TEST_TOKEN)
    return {
        "app": app,
        "client": TestClient(app, base_url=BASE_URL, headers={"X-Rafiq-Token": TEST_TOKEN}),
        "anonymous": TestClient(app, base_url=BASE_URL),
    }


def _guard_check(path, method="GET", query=b""):
    # Straight to the guard, because the HTTP client tidies "../" out of a URL
    # before sending it and a hostile client would not.
    return server_module.LocalOnlyGuard(None, TEST_PORT, TEST_TOKEN).check({
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query,
        "headers": [(b"host", f"127.0.0.1:{TEST_PORT}".encode())],
    })


def test_world_data_needs_the_header_token(world_env):
    anonymous = world_env["anonymous"]
    assert anonymous.get("/api/world").status_code == 401
    assert anonymous.get("/api/world", headers={"X-Rafiq-Token": "nope"}).status_code == 401
    assert anonymous.get(f"/api/world?token={TEST_TOKEN}").status_code == 401

    r = world_env["client"].get("/api/world")
    assert r.status_code == 200
    assert r.json() == {"projects": ["stub"]}


def test_world_page_hands_out_the_token_under_a_strict_policy(world_env):
    r = world_env["anonymous"].get("/world")
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert f'<meta name="rafiq-token" content="{TEST_TOKEN}">' in r.text
    assert "__RAFIQ_TOKEN__" not in r.text
    for name, value in server_module.INDEX_SECURITY_HEADERS.items():
        if name != "Content-Security-Policy":
            assert r.headers[name] == value
    assert r.headers["x-content-type-options"] == "nosniff"

    policy = dict(
        part.split(" ", 1) for part in r.headers["content-security-policy"].split("; ")
    )
    assert policy == {
        "default-src": "'none'",
        "script-src": "'self'",
        "style-src": "'self'",
        "style-src-attr": "'unsafe-inline'",
        "img-src": "'self' blob: data:",
        "connect-src": "'self'",
        "base-uri": "'none'",
        "form-action": "'none'",
        "frame-ancestors": "'none'",
    }


@pytest.mark.parametrize("path, content_type", [
    ("/world/main.js", "text/javascript; charset=utf-8"),
    ("/world/style.css", "text/css; charset=utf-8"),
    ("/world/names.json", "application/json; charset=utf-8"),
    ("/world/island.glb", "model/gltf-binary"),
])
def test_world_assets_load_without_a_token_and_never_contain_it(world_env, path, content_type):
    r = world_env["anonymous"].get(path)
    assert r.status_code == 200
    assert r.content == WORLD_TEST_FILES[path.rsplit("/", 1)[1]]
    assert r.headers["content-type"] == content_type
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert TEST_TOKEN not in r.text
    assert TEST_TOKEN not in str(r.headers)
    assert world_env["anonymous"].head(path).status_code == 200


@pytest.mark.parametrize("host", ["evil.example:8765", "127.0.0.1:9999", "127.0.0.1"])
@pytest.mark.parametrize("path", ("/world", "/api/world", "/world/missing.js", *WORLD_ASSET_PATHS))
def test_world_routes_reject_a_foreign_host(world_env, path, host):
    r = world_env["client"].get(path, headers={"Host": host})
    assert r.status_code == 403
    assert TEST_TOKEN not in r.text


@pytest.mark.parametrize("path", [
    "/world/missing.js",
    "/world/index.html",
    "/world/MAIN.JS",
    "/world/main.js/",
    "/world/main.js%00",
    "/world/%2e%2e/index.html",
    "/world/..%2findex.html",
    "/world/..%5cindex.html",
    "/world/%2e%2e%2f%2e%2e%2fserver.py",
    "/world/..%252findex.html",
    "/world/x%2fmain.js",
    "/world/C:%5cWindows%5cwin.ini",
])
def test_unknown_and_traversal_names_are_refused(world_env, path):
    r = world_env["anonymous"].get(path, follow_redirects=False)
    assert r.status_code == 401
    # Holding the token must not turn a name into a file path either.
    r = world_env["client"].get(path, follow_redirects=False)
    assert r.status_code in (307, 404)
    assert "FastAPI" not in r.text


@pytest.mark.parametrize("path", [
    "/world/", "/world/../index.html", "/world/../world/main.js", "/world/./main.js",
    "/world//main.js", "/world/main.js?x", "/worldmain.js", "/world/..\\index.html",
])
def test_guard_exempts_whole_asset_paths_only(world_env, path):
    assert _guard_check(path)[0] == 401
    assert _guard_check("/world/main.js") is None


def test_world_exemption_covers_only_reads(world_env):
    for path in WORLD_ASSET_PATHS:
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            assert world_env["anonymous"].request(method, path).status_code == 401, (method, path)
        assert world_env["client"].post(path).status_code == 405
    assert world_env["anonymous"].post("/world").status_code == 405


# --- Rafiq World: opening a project and remembering seen stages --------------

WORLD_POSTS = (
    ("/api/world/open", {"project": "x", "where": "folder"}),
    ("/api/world/seen", {"stages": {"x": 1}}),
)


@pytest.fixture
def world_projects(test_env, tmp_path, monkeypatch):
    """The real World model over two made-up folders, with launches recorded."""
    import opencode_sessions
    import recent_projects
    from companion import personal_os, project_opener

    sources = server_module.world_sources
    folders = {name: tmp_path / "code" / name for name in ("shop & co", "hidden")}
    for path in folders.values():
        path.mkdir(parents=True)
    monkeypatch.setattr(sources, "CONFIG_PATH", tmp_path / "world.json")
    monkeypatch.setattr(sources, "STATE_PATH", tmp_path / "world_state.json")
    monkeypatch.setattr(sources, "SEEN_PATH", tmp_path / "world_seen.json")
    (tmp_path / "world.json").write_text(
        json.dumps({"hideProjects": [str(folders["hidden"])]}), encoding="utf-8"
    )
    monkeypatch.setattr(recent_projects, "discover_recent_projects", lambda limit=5: [
        {"path": str(p), "name": p.name, "modified_at": 1.0} for p in folders.values()
    ])
    monkeypatch.setattr(personal_os, "list_projects", lambda: [])
    monkeypatch.setattr(opencode_sessions, "query_token_totals", lambda: [])
    # pytest's own folders live in the real temp folder, which is not a project.
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    sources.reset_caches()

    opened = []
    monkeypatch.setattr(project_opener.os, "startfile", lambda *a: opened.append(("folder", a)))
    monkeypatch.setattr(
        project_opener.subprocess, "Popen", lambda *a, **k: opened.append(("terminal", a))
    )
    yield {
        "client": test_env["client"],
        "anonymous": TestClient(test_env["app"], base_url=BASE_URL),
        "folders": folders, "opened": opened, "seen_path": tmp_path / "world_seen.json",
        "id": folders["shop & co"].as_posix().lower(),
        "hidden_id": folders["hidden"].as_posix().lower(),
    }
    sources.reset_caches()


@pytest.mark.parametrize("path, body", WORLD_POSTS)
def test_world_posts_have_the_same_guards_as_the_others(world_projects, path, body):
    client, anonymous = world_projects["client"], world_projects["anonymous"]
    if "project" in body:
        body = {**body, "project": world_projects["id"]}
    else:
        body = {"stages": {world_projects["id"]: 1}}
    assert anonymous.post(path, json=body).status_code == 401
    assert anonymous.post(path, json=body, headers={"X-Rafiq-Token": "nope"}).status_code == 401
    assert anonymous.post(f"{path}?token={TEST_TOKEN}", json=body).status_code == 401
    for origin in ("http://evil.example", "null"):
        assert client.post(path, json=body, headers={"Origin": origin}).status_code == 403
    assert client.post(path, json=body, headers={"Host": "evil.example"}).status_code == 403
    assert client.get(path).status_code == 405
    assert world_projects["opened"] == []
    assert not world_projects["seen_path"].exists()
    assert client.post(path, json=body, headers={"Origin": BASE_URL}).status_code == 200


def test_world_open_starts_the_right_thing_once(world_projects):
    client, opened = world_projects["client"], world_projects["opened"]
    assert world_projects["id"] in [p["id"] for p in client.get("/api/world").json()["projects"]]
    for where in ("folder", "terminal"):
        r = client.post("/api/world/open", json={"project": world_projects["id"], "where": where})
        assert (r.status_code, r.json()) == (200, {"ok": True})
    assert [kind for kind, _ in opened] == ["folder", "terminal"]


def test_world_open_refuses_what_the_world_does_not_show(world_projects):
    client, folders = world_projects["client"], world_projects["folders"]
    refused = [
        world_projects["hidden_id"], "unsorted", str(folders["shop & co"]), "C:/Windows", "c:",
        "//server/share", world_projects["id"] + "/../hidden", "calc.exe",
    ]
    folders["shop & co"].rmdir()
    for project in (*refused, world_projects["id"]):
        for where in ("folder", "terminal"):
            r = client.post("/api/world/open", json={"project": project, "where": where})
            assert r.status_code == 404, project
    assert world_projects["opened"] == []


@pytest.mark.parametrize("body", [
    {}, {"project": "x"}, {"where": "folder"}, {"project": "", "where": "folder"},
    {"project": 3, "where": "folder"}, {"project": ["x"], "where": "folder"},
    {"project": "x", "where": "Folder"}, {"project": "x", "where": "calc"},
    {"project": "x" * 5000, "where": "folder"}, [],
], ids=lambda body: repr(body)[:40])
def test_world_open_rejects_an_invalid_body(world_projects, body):
    assert world_projects["client"].post("/api/world/open", json=body).status_code == 422
    assert world_projects["opened"] == []


@pytest.mark.parametrize("where", ["folder", "terminal"])
def test_world_open_reports_a_failed_launch(world_projects, monkeypatch, where):
    from companion import project_opener

    def fail(*args, **kwargs):
        raise OSError("no")

    monkeypatch.setattr(project_opener.os, "startfile", fail)
    monkeypatch.setattr(project_opener.subprocess, "Popen", fail)
    r = world_projects["client"].post(
        "/api/world/open", json={"project": world_projects["id"], "where": where}
    )
    assert r.status_code == 502
    assert str(world_projects["folders"]["shop & co"]) not in r.text


def test_world_seen_is_returned_with_the_model(world_projects):
    client, project_id = world_projects["client"], world_projects["id"]

    def seen():
        return {p["id"]: p["seenStage"] for p in client.get("/api/world").json()["projects"]}

    assert seen() == {project_id: None}
    for stage in (7, 3):
        r = client.post("/api/world/seen", json={"stages": {project_id: stage, "c:/nope": 2}})
        assert (r.status_code, r.json()) == (200, {"ok": True})
        assert seen() == {project_id: stage}


@pytest.mark.parametrize("stages", [
    None, [], 3, {"x": True}, {"x": "3"}, {"x": 3.5}, {"x": None}, {"x": 0}, {"x": 10},
    {"x" * 5000: 1}, {f"p{i}": 1 for i in range(2001)},
], ids=lambda stages: repr(stages)[:40])
def test_world_seen_rejects_an_invalid_body(world_projects, stages):
    r = world_projects["client"].post("/api/world/seen", json={"stages": stages})
    assert r.status_code == 422
    assert not world_projects["seen_path"].exists()


def test_world_seen_says_when_it_could_not_save(world_projects, monkeypatch):
    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(server_module.world_sources, "_write_json", full)
    r = world_projects["client"].post(
        "/api/world/seen", json={"stages": {world_projects["id"]: 2}}
    )
    assert r.status_code == 503


def test_source_hash_changes_with_any_world_file(tmp_path):
    folder = tmp_path / "world"
    folder.mkdir()
    for name, data in WORLD_TEST_FILES.items():
        (folder / name).write_bytes(data)

    def current():
        return server_module.compute_source_hash("page", server_module.load_world_files(folder))

    seen = [current()]
    assert current() == seen[0]
    for name in WORLD_TEST_FILES:
        (folder / name).write_bytes(b"changed")
        seen.append(current())
    (folder / "main.js").rename(folder / "renamed.js")
    seen.append(current())
    (folder / "renamed.js").unlink()
    seen.append(current())
    assert len(set(seen)) == len(seen)


def test_line_endings_do_not_make_the_same_code_look_outdated():
    unix = server_module.compute_source_hash("a\nb", {"main.js": b"x\ny\n"})
    assert server_module.compute_source_hash("a\r\nb", {"main.js": b"x\r\ny\r\n"}) == unix


def test_running_daemon_reports_the_hash_that_includes_world_files():
    # app_window.py compares this module's constant with what /api/ping sends.
    assert server_module.SOURCE_HASH == server_module.compute_source_hash(
        server_module.INDEX_HTML, server_module.WORLD_FILES
    )
    assert server_module.SOURCE_HASH != server_module.compute_source_hash(
        server_module.INDEX_HTML, {**server_module.WORLD_FILES, "layout.js": b"edited"}
    )


def test_only_servable_world_files_are_loaded(tmp_path):
    for name in ("index.html", "main.js", "notes.md", "other.html", ".env"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    (tmp_path / "folder.js").mkdir()
    assert sorted(server_module.load_world_files(tmp_path)) == ["index.html", "main.js"]


def test_missing_world_files_do_not_stop_the_server(test_env, tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    for folder in (tmp_path / "absent", empty):
        files = server_module.load_world_files(folder)
        assert files == {}
        monkeypatch.setattr(server_module, "WORLD_FILES", files)
        client = TestClient(create_app(port=TEST_PORT, token=TEST_TOKEN), base_url=BASE_URL)
        assert client.get("/").status_code == 200
        assert client.get("/world").status_code == 404
        assert client.get("/world/main.js").status_code == 401


def test_shipped_world_page_carries_the_token_tag(test_env):
    r = test_env["client"].get("/world")
    assert r.status_code == 200
    assert f'<meta name="rafiq-token" content="{TEST_TOKEN}">' in r.text
