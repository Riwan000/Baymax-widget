"""Unit tests for Personal OS v1.0 Phase 1 (firewall, parking, priority, harness reader)."""

import json

import pytest

from companion import personal_os, personal_os_llm
from companion.brain import llm, memory
from scripts import pos_cli


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "test_profile.db"
    memory.init_db(path)
    return path


def test_firewall_allows_up_to_three_active_and_blocks_fourth(db_path):
    personal_os.upsert_project("HireHoo", state="active", lane="primary", project_type="startup", db_path=db_path)
    personal_os.upsert_project("Inferly", state="active", lane="secondary", project_type="side", db_path=db_path)
    personal_os.upsert_project("Income", state="active", lane="protected", project_type="client", db_path=db_path)

    with pytest.raises(personal_os.FirewallError):
        personal_os.upsert_project("EV Market", state="active", project_type="startup", db_path=db_path)

    active = personal_os.list_projects(state="active", db_path=db_path)
    assert len(active) == 3


def test_firewall_swap_one_in_one_out(db_path):
    personal_os.upsert_project("HireHoo", state="active", db_path=db_path)
    personal_os.upsert_project("Inferly", state="active", db_path=db_path)
    personal_os.upsert_project("Income", state="active", db_path=db_path)

    new_proj = personal_os.upsert_project(
        "Baymax World",
        state="active",
        swap_out_slug="inferly",
        db_path=db_path,
    )
    assert new_proj["state"] == "active"

    paused = memory.get_pos_project("inferly", db_path=db_path)
    assert paused["state"] == "incubation"
    assert "baymax-world" in paused["park_reason"]

    active_slugs = {p["slug"] for p in personal_os.list_projects(state="active", db_path=db_path)}
    assert active_slugs == {"hirehoo", "income", "baymax-world"}


def test_parked_projects_and_ideas_surface_only_when_due(db_path):
    personal_os.upsert_project("Old Idea", state="active", db_path=db_path)
    personal_os.park_project(
        "old-idea",
        parked_until="2027-01-15",
        park_reason="After HireHoo pilot",
        db_path=db_path,
    )

    due_idea = personal_os.capture_idea(
        "Voice notes",
        problem="Slow mobile capture",
        estimated_value=4,
        parked_until="2026-12-20",
        park_reason="Check next Sunday",
        db_path=db_path,
    )
    future_idea = personal_os.capture_idea(
        "EV charging marketplace",
        problem="Fragmented chargers",
        estimated_value=5,
        parked_until="2027-02-01",
        park_reason="Too early",
        db_path=db_path,
    )
    assert due_idea["status"] == "deferred"
    assert future_idea["status"] == "deferred"

    before = personal_os.get_due_for_review(as_of="2026-12-22", db_path=db_path)
    assert [i["id"] for i in before["ideas"]] == [due_idea["id"]]
    assert before["projects"] == []

    later = personal_os.get_due_for_review(as_of="2027-01-20", db_path=db_path)
    assert [p["slug"] for p in later["projects"]] == ["old-idea"]
    assert len(later["ideas"]) == 1


def test_activating_parked_project_clears_parking_metadata(db_path):
    personal_os.upsert_project(
        "Research Lab",
        state="incubation",
        parked_until="2027-01-01",
        park_reason="Waiting for dataset",
        db_path=db_path,
    )
    activated = personal_os.set_project_state("research-lab", state="active", db_path=db_path)
    assert activated["state"] == "active"
    assert activated["parked_until"] == ""
    assert activated["park_reason"] == ""


def test_priority_score_and_daily_plan_respect_blockers_and_must_win(db_path):
    assert personal_os.compute_priority_score(impact=5, alignment=5, urgency=5, effort=1) == 125.0
    assert personal_os.compute_priority_score(impact=2, alignment=2, urgency=2, effort=4) == 2.0

    low_id = memory.add_todo("Redesign dashboard", impact=2, alignment=2, urgency=1, effort=5, db_path=db_path)
    high_id = memory.add_todo("Recruiter outreach", impact=5, alignment=5, urgency=5, effort=2, db_path=db_path)
    mid_id = memory.add_todo("Inferly eval", impact=4, alignment=5, urgency=3, effort=2, db_path=db_path)
    blocked_id = memory.add_todo(
        "Publish benchmark",
        impact=5,
        alignment=5,
        urgency=5,
        effort=1,
        blocker="Need baseline dataset",
        db_path=db_path,
    )
    # Star low_id as must-win to verify explicit pin beats raw score.
    memory.set_must_win(low_id, db_path=db_path)

    plan = personal_os.get_daily_plan(db_path=db_path)
    assert plan["primary"]["id"] == low_id
    assert [t["id"] for t in plan["supporting"]] == [high_id, mid_id]
    assert [t["id"] for t in plan["blocked"]] == [blocked_id]


def test_normalize_repo_path_and_readonly_harness_stage(tmp_path):
    repo = tmp_path / "HireHoo"
    repo.mkdir()
    norm = personal_os.normalize_repo_path(str(repo))
    assert "\\" not in norm
    assert norm == norm.lower()
    assert personal_os.normalize_repo_path("") == ""

    assert personal_os.read_harness_stage(str(repo)) is None

    (repo / ".engineer-harness.json").write_text(json.dumps({"profile": "full"}), encoding="utf-8")
    (repo / ".engineer-harness").mkdir()
    (repo / ".engineer-harness" / "state.json").write_text(
        json.dumps({"currentStage": 7, "profile": "full", "stageStartedAt": "2026-12-20T10:00:00Z"}),
        encoding="utf-8",
    )
    stage = personal_os.read_harness_stage(str(repo))
    assert stage["managed"] is True
    assert stage["stage_id"] == 7
    assert stage["slug"] == "domain-execution"
    assert stage["source"] == "harness"


def test_handoff_and_markdown_mirrors(db_path, tmp_path):
    mirror_dir = tmp_path / "mirrors"
    personal_os.upsert_project(
        "Inferly",
        state="active",
        lane="secondary",
        project_type="side",
        objective="Provider-independent reasoning framework",
        current_milestone="Majority voting",
        db_path=db_path,
    )
    personal_os.capture_idea(
        "Voice capture",
        problem="Slow mobile entry",
        estimated_value=4,
        parked_until="2027-01-10",
        park_reason="Revisit in Jan",
        db_path=db_path,
    )
    personal_os.save_handoff(
        "inferly",
        what_i_was_doing="Implementing majority voting",
        what_changed="Added aggregator",
        current_state="Tie-break test failing",
        blocker="Need tie-break rule",
        next_action="Fix tie-break and rerun pytest",
        relevant_files="reasoning/majority_vote.py",
        resume_cost="low",
        db_path=db_path,
        mirror_dir=mirror_dir,
    )

    assert (mirror_dir / "OPERATING_RULES.md").is_file()
    registry = (mirror_dir / "PROJECT_REGISTRY.md").read_text(encoding="utf-8")
    assert "Inferly" in registry
    assert "Active (1)" in registry

    inbox = (mirror_dir / "INBOX.md").read_text(encoding="utf-8")
    assert "Voice capture" in inbox
    assert "2027-01-10" in inbox

    state_md = (mirror_dir / "projects" / "inferly" / "STATE.md").read_text(encoding="utf-8")
    assert "Fix tie-break and rerun pytest" in state_md
    assert "reasoning/majority_vote.py" in state_md


def test_build_task_contract_yaml(db_path):
    todo_id = memory.add_todo("Implement majority voting", project="Inferly", db_path=db_path)
    contract = personal_os.build_task_contract(todo_id, db_path=db_path)
    assert contract["project_slug"] == "inferly"
    assert f"id: POS-{todo_id}" in contract["yaml"]
    assert "companion/data/notes/personal_os/projects/inferly/STATE.md" in contract["yaml"]
    assert "autonomy: bounded" in contract["yaml"]


def test_llm_helpers_fallback_when_ollama_offline(monkeypatch):
    monkeypatch.setattr(llm, "is_ollama_available", lambda: False)

    triage = personal_os_llm.draft_idea_triage("New tool", problem="Too many tabs")
    assert triage["source"] == "fallback"
    assert triage["estimated_value"] == 3

    handoff = personal_os_llm.draft_handoff("hirehoo", "Sent 5 messages")
    assert handoff["source"] == "fallback"
    assert handoff["what_i_was_doing"] == "Sent 5 messages"

    contract = personal_os_llm.draft_task_contract("task:\n  id: POS-1\n", "Ship MVP")
    assert contract["source"] == "fallback"
    assert "id: POS-1" in contract["yaml"]

    review = personal_os_llm.draft_weekly_review("Active: HireHoo")
    assert review["source"] == "fallback"
    assert "Weekly Review" in review["markdown"]


def test_llm_helpers_parse_mocked_ollama_responses(monkeypatch):
    monkeypatch.setattr(llm, "is_ollama_available", lambda: True)
    monkeypatch.setattr(llm, "resolve_installed_model", lambda preferred=None: preferred or "phi3:3.8b")

    responses = iter([
        ('{"problem": "Slow handoffs", "estimated_value": 5, "suggested_project": "widget"}', "stop"),
        ('{"what_i_was_doing": "Coding", "what_changed": "API", "current_state": "Green", "blocker": "", "next_action": "Ship", "relevant_files": "app.py", "resume_cost": "low"}', "stop"),
        ('```yaml\ntask:\n  id: POS-1\n  acceptance_criteria:\n    - Tests pass\n```', "stop"),
        ("## Summary\n- Shipped Phase 2", "stop"),
    ])
    monkeypatch.setattr(llm, "query_ollama_full", lambda **kwargs: next(responses))

    triage = personal_os_llm.draft_idea_triage("Auto handoff", active_projects=["widget"])
    assert triage["source"] == "ollama"
    assert triage["estimated_value"] == 5
    assert triage["suggested_project"] == "widget"

    handoff = personal_os_llm.draft_handoff("widget", "built api")
    assert handoff["source"] == "ollama"
    assert handoff["next_action"] == "Ship"

    contract = personal_os_llm.draft_task_contract("task:\n  id: POS-1\n", "Ship")
    assert contract["source"] == "ollama"
    assert "```" not in contract["yaml"]
    assert "Tests pass" in contract["yaml"]

    review = personal_os_llm.draft_weekly_review("Outputs: Phase 2")
    assert review["source"] == "ollama"
    assert "Shipped Phase 2" in review["markdown"]


def test_cli_smoke_workflow(db_path, tmp_path, capsys):
    mirror_dir = tmp_path / "cli_mirrors"
    base = ["--db", str(db_path), "--mirror-dir", str(mirror_dir)]

    assert pos_cli.main(base + ["project-add", "HireHoo", "--state", "active", "--lane", "primary", "--type", "startup"]) == 0
    assert pos_cli.main(base + ["capture", "Recruiter template", "--until", "2026-12-01", "--reason", "Check Sunday"]) == 0
    todo_id = memory.add_todo("Send 5 pilot emails", project="hirehoo", db_path=db_path)

    assert pos_cli.main(base + ["status"]) == 0
    out = capsys.readouterr().out
    assert "HireHoo" in out
    assert "Send 5 pilot emails" in out

    assert pos_cli.main(base + ["due", "--as-of", "2026-12-22"]) == 0
    due_out = capsys.readouterr().out
    assert "Recruiter template" in due_out

    assert pos_cli.main(base + ["contract", str(todo_id)]) == 0
    ct_out = capsys.readouterr().out
    assert f"id: POS-{todo_id}" in ct_out
    assert (mirror_dir / "PROJECT_REGISTRY.md").is_file()


def test_dashboard_os_api_and_firewall(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from companion.dashboard import server

    db = tmp_path / "api_pos.db"
    mirrors = tmp_path / "api_mirrors"
    memory.init_db(db)
    monkeypatch.setattr(memory, "DB_PATH", db)
    monkeypatch.setattr(personal_os, "DEFAULT_MIRROR_DIR", mirrors)
    # Default args capture original DB_PATH/mirror_dir at def time, so route through helpers cleanly.
    orig_upsert = personal_os.upsert_project
    orig_list = personal_os.list_projects
    orig_state = personal_os.set_project_state
    orig_cap = personal_os.capture_idea
    orig_due = personal_os.get_due_for_review
    orig_plan = personal_os.get_daily_plan
    orig_export = personal_os.export_mirrors
    orig_handoff = personal_os.save_handoff
    orig_contract = personal_os.build_task_contract
    orig_list_ideas = memory.list_pos_ideas
    orig_list_out = memory.list_pos_outputs

    monkeypatch.setattr(personal_os, "upsert_project", lambda *a, **kw: orig_upsert(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "list_projects", lambda *a, **kw: orig_list(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "set_project_state", lambda *a, **kw: orig_state(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "capture_idea", lambda *a, **kw: orig_cap(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "get_due_for_review", lambda *a, **kw: orig_due(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "get_daily_plan", lambda *a, **kw: orig_plan(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "export_mirrors", lambda *a, **kw: orig_export(mirror_dir=mirrors, db_path=db))
    monkeypatch.setattr(personal_os, "save_handoff", lambda *a, **kw: orig_handoff(*a, **{**kw, "db_path": db, "mirror_dir": mirrors}))
    monkeypatch.setattr(personal_os, "build_task_contract", lambda *a, **kw: orig_contract(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(memory, "list_pos_ideas", lambda *a, **kw: orig_list_ideas(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(memory, "list_pos_outputs", lambda *a, **kw: orig_list_out(*a, **{**kw, "db_path": db}))

    app = server.create_app(port=8765)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    token = app.state.token
    headers = {server.TOKEN_HEADER: token}

    # Auth guard rejects missing token.
    assert client.get("/api/os/summary").status_code == 401

    # Active cap enforced with HTTP 409.
    for name in ("P1", "P2", "P3"):
        r = client.post("/api/os/projects", json={"name": name, "state": "active"}, headers=headers)
        assert r.status_code == 200
    r4 = client.post("/api/os/projects", json={"name": "P4", "state": "active"}, headers=headers)
    assert r4.status_code == 409

    # Swap succeeds.
    r_swap = client.post(
        "/api/os/projects",
        json={"name": "P4", "state": "active", "swap_out_slug": "p2"},
        headers=headers,
    )
    assert r_swap.status_code == 200

    # Idea capture + handoff + summary + contract.
    assert client.post("/api/os/ideas", json={"title": "Park me", "parked_until": "2026-12-01"}, headers=headers).status_code == 200
    assert client.post("/api/os/handoff", json={"project_slug": "p1", "next_action": "Ship"}, headers=headers).status_code == 200
    assert (mirrors / "projects" / "p1" / "STATE.md").is_file()

    todo_id = memory.add_todo("Build API test", project="p1", db_path=db)
    r_ct = client.get(f"/api/os/contract/{todo_id}", headers=headers)
    assert r_ct.status_code == 200
    assert f"POS-{todo_id}" in r_ct.json()["yaml"]

    r_sum = client.get("/api/os/summary", headers=headers)
    assert r_sum.status_code == 200
    assert len(r_sum.json()["active_projects"]) == 3
    assert "parked_warnings" in r_sum.json()

    # Known projects dropdown, handoff draft, and Sunday review endpoints.
    orig_known = personal_os.get_known_projects
    orig_ctx = personal_os.build_weekly_review_context
    orig_add_rev = memory.add_pos_review
    orig_list_rev = memory.list_pos_reviews
    monkeypatch.setattr(personal_os, "get_known_projects", lambda *a, **kw: orig_known(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(personal_os, "build_weekly_review_context", lambda *a, **kw: orig_ctx(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(memory, "add_pos_review", lambda *a, **kw: orig_add_rev(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(memory, "list_pos_reviews", lambda *a, **kw: orig_list_rev(*a, **{**kw, "db_path": db}))
    monkeypatch.setattr(llm, "is_ollama_available", lambda: False)

    r_known = client.get("/api/os/known-projects", headers=headers)
    assert r_known.status_code == 200
    assert any(p["slug"] == "p1" for p in r_known.json()["projects"])

    r_draft = client.post("/api/os/handoff/draft", json={"project_slug": "p1", "notes": "wired UI"}, headers=headers)
    assert r_draft.status_code == 200
    assert r_draft.json()["draft"]["source"] == "fallback"

    r_rev = client.get("/api/os/review", headers=headers)
    assert r_rev.status_code == 200
    assert "Active Projects" in r_rev.json()["context_md"]

    r_save_rev = client.post("/api/os/review", json={"summary_md": "Shipped week 1"}, headers=headers)
    assert r_save_rev.status_code == 200
    assert r_save_rev.json()["review"]["summary_md"] == "Shipped week 1"


def test_parked_session_drift_warnings(db_path, tmp_path):
    from types import SimpleNamespace

    parked_dir = tmp_path / "ParkedApp"
    parked_dir.mkdir()
    personal_os.upsert_project(
        "Parked App",
        state="incubation",
        repo_path=str(parked_dir),
        parked_until="2027-01-15",
        park_reason="After launch",
        db_path=db_path,
    )
    sessions = [
        SimpleNamespace(project="ParkedApp", cwd=str(parked_dir), status="running", display_status="running"),
        SimpleNamespace(project="Other", cwd=str(tmp_path / "Other"), status="finished", display_status="finished"),
    ]
    warnings = personal_os.find_parked_session_warnings(sessions, db_path=db_path)
    assert len(warnings) == 1
    assert warnings[0]["slug"] == "parked-app"
    assert "2027-01-15" in warnings[0]["message"]


def test_known_projects_merges_pos_and_recent(db_path, tmp_path):
    personal_os.upsert_project("HireHoo", state="active", db_path=db_path)
    recent = [
        {"name": "HireHoo", "path": str(tmp_path / "HireHoo")},
        {"name": "Inferly", "path": str(tmp_path / "Inferly")},
    ]
    merged = personal_os.get_known_projects(recent_projects_list=recent, db_path=db_path)
    slugs = [p["slug"] for p in merged]
    assert slugs == ["hirehoo", "inferly"]
    assert merged[0]["source"] == "personal_os"
    assert merged[1]["source"] == "recent"
