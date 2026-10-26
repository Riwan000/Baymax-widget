"""Unit and integration tests for Baymax Mission Control FastAPI backend."""

import csv
from datetime import datetime, timezone
import json
import time
import pytest
from fastapi.testclient import TestClient

import status_store
from companion.brain import memory
from companion.dashboard.server import create_app
from companion.health.sensor import health_manager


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

    app = create_app()
    client = TestClient(app)
    return {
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
    assert data["service"] == "baymax-mission-control"

    # Test index HTML
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "Baymax Mission Control" in r_index.text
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
        "updatedAt": time.time(),
    }
    session_file.write_text(json.dumps(session_data), encoding="utf-8")

    # Send allow permission
    r_allow = client.post("/api/sessions/perm_test_123/permission", json={"decision": "allow"})
    assert r_allow.status_code == 200
    assert r_allow.json() == {"ok": True, "decision": "allow"}

    # Verify response file was written to status directory
    resp_file = status_dir / "_perm_response_perm_test_123.json"
    assert resp_file.exists()
    resp_content = json.loads(resp_file.read_text(encoding="utf-8"))
    assert resp_content["decision"] == "allow"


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
