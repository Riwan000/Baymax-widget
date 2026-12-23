"""Rafiq World's data model: the pure rules, then the sources behind them."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile

import pytest

import opencode_sessions
import recent_projects
import status_store
from companion import personal_os, world_model, world_sources
from status_store import Session

NOW = 1_800_000_000.0


# --- Pure rules --------------------------------------------------------------

@pytest.mark.parametrize("status, tool, age, expected", [
    ("permission", "Edit", 0, "permission"),
    ("running", "Edit", 0, "editing"),
    ("running", "write_to_file", 0, "editing"),
    ("running", "apply_patch", 0, "editing"),
    ("running", "Bash", 0, "running"),
    ("running", "", 0, "thinking"),
    ("finished", "", 1, "done"),
    ("finished", "", 60, "idle"),
    ("idle", "", 0, "idle"),
    ("stale", "Bash", 900, "stale"),
    ("something-new", "", 0, "idle"),
])
def test_session_state(status, tool, age, expected):
    assert world_model.derive_state(status, tool, NOW - age, NOW) == expected


def test_type_priority_and_default_never_hides_a_real_answer():
    pick = world_model.pick_type
    assert pick(("manual", "client"), ("personal_os", "side")) == ("client", "manual")
    assert pick(("manual", None), ("personal_os", "default"), ("harness", "research")) == (
        "research", "harness"
    )
    assert pick(("manual", None), ("harness", "castle")) == ("default", "default")


def test_stage_priority_and_guesses_are_labelled():
    harness = {"stage_id": 4, "source": "harness"}
    assert world_model.pick_stage(2, harness)["source"] == "manual"
    assert world_model.pick_stage(None, harness)["id"] == 4
    guess = world_model.pick_stage(None, None)
    assert (guess["id"], guess["source"]) == (7, "default")
    assert world_model.pick_stage(None, {"stage_id": None, "source": "marker_only"})["id"] == 7


def test_slots_never_move_and_gaps_are_reused():
    slots = world_model.assign_slots({}, ["b", "a"])
    assert slots == {"b": 0, "a": 1}
    assert world_model.assign_slots(slots, ["c", "a", "b"]) == {"b": 0, "a": 1, "c": 2}
    assert world_model.assign_slots({"z": 1}, ["n"]) == {"z": 1, "n": 0}


# --- Sources -----------------------------------------------------------------

def session(cwd, session_id="s1", **over):
    values = {
        "session_id": session_id, "project": "p", "cwd": str(cwd), "task": "secret task",
        "status": "running", "display_status": "running",
        "started_at": NOW - 100, "updated_at": NOW,
        "prompt": "secret prompt", "alert_full": "secret alert",
        "current_tool_detail": "secret detail",
    }
    values.update(over)
    return Session(**values)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """World with every source faked; tests fill in the lists."""
    data = {"sessions": [], "recent": [], "pos": [], "opencode": []}
    monkeypatch.setattr(world_sources, "CONFIG_PATH", tmp_path / "world.json")
    monkeypatch.setattr(world_sources, "STATE_PATH", tmp_path / "world_state.json")
    monkeypatch.setattr(status_store, "HISTORY_CSV_PATH", tmp_path / "history.csv")
    monkeypatch.setattr(status_store, "get_sessions", lambda: data["sessions"])
    monkeypatch.setattr(
        recent_projects, "discover_recent_projects", lambda limit=5: data["recent"][:limit]
    )
    monkeypatch.setattr(personal_os, "list_projects", lambda: data["pos"])
    monkeypatch.setattr(opencode_sessions, "query_token_totals", lambda: data["opencode"])
    # pytest's own folders live in the real temp folder, which is not a project.
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    world_sources.reset_caches()

    def folder(name):
        path = tmp_path / "code" / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    data["folder"] = folder
    data["tmp"] = tmp_path
    yield data
    world_sources.reset_caches()


def recent(path, used=NOW):
    return {"path": str(path), "name": path.name, "modified_at": used}


def by_name(model):
    return {p["name"]: p for p in model["projects"]}


def test_sources_merge_into_one_project_whatever_the_casing(world):
    path = world["folder"]("Shop")
    world["recent"] = [recent(path)]
    world["pos"] = [{"name": "My Shop", "repo_path": str(path).lower(), "project_type": "client"}]
    world["sessions"] = [session(str(path).upper()), session(path, "s2", display_status="permission")]
    model = world_sources.get_world(NOW)
    assert len(model["projects"]) == 1
    project = model["projects"][0]
    assert (project["name"], project["type"], project["typeSource"]) == (
        "My Shop", "client", "personal_os"
    )
    assert len(project["sessions"]) == 2
    assert project["state"] == "permission"


def test_sessions_without_a_folder_go_to_unsorted(world):
    world["sessions"] = [session("")]
    project = world_sources.get_world(NOW)["projects"][0]
    assert (project["id"], project["slot"], project["stage"]) == ("unsorted", None, None)


def test_home_temp_and_drive_folders_are_not_projects(world):
    scratch = world["tmp"] / "temp" / "scratch"
    scratch.mkdir(parents=True)
    places = [Path.home(), scratch, Path(world["tmp"].anchor)]
    world["recent"] = [recent(p) for p in places]
    world["sessions"] = [session(p, str(i)) for i, p in enumerate(places)]
    projects = world_sources.get_world(NOW)["projects"]
    assert [p["id"] for p in projects] == ["unsorted"]
    assert len(projects[0]["sessions"]) == 3


def test_payload_never_carries_user_text(world):
    world["sessions"] = [session(world["folder"]("a")), session("", "s2")]
    assert "secret" not in json.dumps(world_sources.get_world(NOW))


def test_offline_project_and_action_flags(world):
    path = world["folder"]("a")
    world["recent"] = [recent(world["folder"]("quiet"))]
    world["sessions"] = [
        session(path, "ask", status="permission", display_status="permission",
                perm_request_id="r1", shell_pid=42),
        session(path, "open", tool="opencode"),
    ]
    projects = by_name(world_sources.get_world(NOW))
    assert projects["quiet"]["state"] == "offline"
    flags = {s["id"]: (s["canApprove"], s["canFocus"]) for s in projects["a"]["sessions"]}
    assert flags == {"ask": (True, True), "open": (False, False)}


def test_config_overrides_hides_and_ignores_mistakes(world):
    shop, noise = world["folder"]("shop"), world["folder"]("noise")
    world["recent"] = [recent(shop), recent(noise)]
    world["sessions"] = [session(noise)]
    (world["tmp"] / "world.json").write_text(json.dumps({
        "projects": {
            str(shop): {"type": "castle", "stage": True, "displayName": "The Shop"},
            "bad": 3,
        },
        "hideProjects": [str(noise), 7],
    }), encoding="utf-8")
    model = world_sources.get_world(NOW)
    assert [p["name"] for p in model["projects"]] == ["The Shop"]
    assert model["projects"][0]["stage"]["source"] == "default"

    (world["tmp"] / "world.json").write_text("{oops", encoding="utf-8")
    assert len(world_sources.get_world(NOW)["projects"]) == 2


def test_harness_marker_can_supply_a_type(world):
    path = world["folder"]("lab")
    (path / ".engineer-harness.json").write_text('{"projectType": "research"}', encoding="utf-8")
    world["recent"] = [recent(path)]
    project = world_sources.get_world(NOW)["projects"][0]
    assert (project["type"], project["typeSource"]) == ("research", "harness")


@pytest.mark.parametrize("target, name", [
    (status_store, "get_sessions"),
    (recent_projects, "discover_recent_projects"),
    (personal_os, "list_projects"),
    (personal_os, "read_harness_stage"),
    (opencode_sessions, "query_token_totals"),
    (world_sources, "history_totals"),
])
def test_one_broken_source_never_breaks_the_world(world, monkeypatch, target, name):
    path = world["folder"]("a")
    world["recent"] = [recent(path)]
    world["sessions"] = [session(path)]

    def broken(*args, **kwargs):
        raise RuntimeError("locked")

    monkeypatch.setattr(target, name, broken)
    assert "a" in by_name(world_sources.get_world(NOW))


def write_history(world, rows):
    lines = ["timestamp,project,cli_or_ide,model,duration_seconds,prompt,tokens_in,tokens_out,context_tokens"]
    lines += [f"{stamp},{name},claude,m,1,hi,{a},{b},0" for stamp, name, a, b in rows]
    (world["tmp"] / "history.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_tokens_add_history_and_opencode_but_not_live_sessions(world):
    path = world["folder"]("Shop")
    today = datetime.now(timezone.utc).isoformat()
    write_history(world, [
        ("2026-01-01T00:00:00+00:00", "shop", 100, 20), (today, "Shop", 5, 5),
        (today, "Shop", "junk", ""), ("bad", "Shop", 1, 0), (today, "proj", 9, 9),
    ])
    world["sessions"] = [session(path, tokens_in=5, tokens_out=5)]
    world["opencode"] = [{"directory": str(path), "tokens": 1000, "updated_at": NOW}]
    model = world_sources.get_world(NOW)
    # "proj" is only a name in history, so it gets no building.
    assert [p["name"] for p in model["projects"]] == ["Shop"]
    assert model["projects"][0]["tokens"] == {"lifetime": 1131, "today": 10, "approximate": True}


def test_deleted_folders_are_not_projects(world):
    world["opencode"] = [
        {"directory": str(world["tmp"] / "gone"), "tokens": 5, "updated_at": NOW}
    ]
    assert world_sources.get_world(NOW)["projects"] == []


# --- Slots on disk -----------------------------------------------------------

def slots_of(model):
    return {p["name"]: p["slot"] for p in model["projects"]}


def test_slots_survive_a_restart_and_new_activity(world):
    a, b, c = (world["folder"](n) for n in "abc")
    world["recent"] = [recent(a, NOW), recent(b, NOW - 10)]
    first = slots_of(world_sources.get_world(NOW))
    assert first == {"a": 0, "b": 1}

    world_sources.reset_caches()
    world["recent"] = [recent(c, NOW + 5), recent(b, NOW + 4), recent(a)]
    assert slots_of(world_sources.get_world(NOW)) == {"a": 0, "b": 1, "c": 2}


def test_a_failed_source_at_startup_does_not_rearrange_the_world(world):
    folders = [world["folder"](n) for n in "abcde"]
    world["recent"] = [recent(f, NOW - i) for i, f in enumerate(folders)]
    before = slots_of(world_sources.get_world(NOW))

    world_sources.reset_caches()
    everything, world["recent"] = world["recent"], []
    world["sessions"] = [session(folders[4])]
    assert slots_of(world_sources.get_world(NOW)) == before

    world["recent"] = everything
    assert slots_of(world_sources.get_world(NOW)) == before


def test_a_deleted_project_goes_but_keeps_its_place(world):
    a, b = world["folder"]("a"), world["folder"]("b")
    world["recent"] = [recent(a, NOW), recent(b, NOW - 5)]
    world_sources.get_world(NOW)
    a.rmdir()
    world_sources.reset_caches()
    world["recent"] = []
    assert slots_of(world_sources.get_world(NOW)) == {"b": 1}
    world["folder"]("a")
    assert slots_of(world_sources.get_world(NOW)) == {"a": 0, "b": 1}


@pytest.mark.parametrize("content", [b'{"slots": {"x": 1, "y": 1}}', b"\xff\xfe\x00bad", b"[]"])
def test_corrupt_slot_file_is_kept_as_evidence(world, content):
    (world["tmp"] / "world_state.json").write_bytes(content)
    world["recent"] = [recent(world["folder"]("a"))]
    assert slots_of(world_sources.get_world(NOW)) == {"a": 0}
    backups = list(world["tmp"].glob("world_state.corrupt-*.json"))
    assert [b.read_bytes() for b in backups] == [content]


def test_locked_slot_file_is_retried_and_never_overwritten(world, monkeypatch):
    a, b = world["folder"]("a"), world["folder"]("b")
    state = world["tmp"] / "world_state.json"
    world["recent"] = [recent(a, NOW), recent(b, NOW - 5)]
    before = slots_of(world_sources.get_world(NOW))
    saved = state.read_bytes()

    world_sources.reset_caches()
    world["recent"] = [recent(b)]
    real_read = Path.read_bytes

    def locked(path):
        if path == state:
            raise PermissionError("in use")
        return real_read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", locked)
        assert slots_of(world_sources.get_world(NOW)) == {"b": 0}
    assert state.read_bytes() == saved
    assert slots_of(world_sources.get_world(NOW)) == before


def test_opencode_failing_at_startup_does_not_move_buildings(world):
    only_opencode = [world["folder"](f"o{i}") for i in range(5)]
    rows = [{"directory": str(f), "tokens": 1, "updated_at": NOW} for f in only_opencode]
    world["opencode"] = rows
    world["recent"] = [recent(world["folder"](n), NOW - 50) for n in "ab"]
    before = slots_of(world_sources.get_world(NOW))

    world_sources.reset_caches()
    world["opencode"] = []
    assert slots_of(world_sources.get_world(NOW)) == before
    world["opencode"] = rows
    assert slots_of(world_sources.get_world(NOW)) == before


def test_history_locked_by_another_program_keeps_the_last_totals(world, monkeypatch):
    world["recent"] = [recent(world["folder"]("a"))]
    write_history(world, [("2026-01-01T00:00:00+00:00", "a", 100, 0)])
    assert world_sources.get_world(NOW)["projects"][0]["tokens"]["lifetime"] == 100
    write_history(world, [("2026-01-01T00:00:00+00:00", "a", 100, 50)])

    def locked(path, today):
        raise PermissionError("in use")

    monkeypatch.setattr(world_sources, "_read_history", locked)
    assert world_sources.get_world(NOW)["projects"][0]["tokens"]["lifetime"] == 100


def test_malformed_session_only_loses_itself(world):
    path = world["folder"]("a")
    world["sessions"] = [
        session(path, "odd", model=5, current_tool={"x": 1}),
        session(path, "broken", updated_at="soon"),
        session(path, "fine"),
    ]
    sessions = world_sources.get_world(NOW)["projects"][0]["sessions"]
    assert [s["id"] for s in sessions] == ["odd", "fine"]


def test_parallel_polls_never_share_a_slot(world):
    folders = [world["folder"](f"p{i}") for i in range(12)]

    def poll(count):
        world["recent"] = [recent(f) for f in folders[:count]]
        return world_sources.get_world(NOW)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(poll, [3, 12, 5, 9, 1, 12, 7, 12]))
    poll(12)
    saved = json.loads((world["tmp"] / "world_state.json").read_text(encoding="utf-8"))["slots"]
    assert sorted(saved.values()) == list(range(12))


# --- OpenCode lifetime totals ------------------------------------------------

def make_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE session_v2 (id TEXT, directory TEXT, model TEXT, parent_id TEXT,"
        " time_updated INTEGER, time_archived INTEGER, tokens_input INTEGER, tokens_output INTEGER)"
    )
    conn.executemany("INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()
    return path


def test_opencode_totals_keep_old_sessions_and_count_each_once(tmp_path):
    claude = json.dumps({"providerID": "claude-agent", "id": "x"})
    first = make_db(tmp_path / "a.db", [
        ("old", "C:/p", None, None, 1000, 5, 10, 1),
        ("child", "C:/p", None, "old", 1000, None, 20, 2),
        ("viaclaude", "C:/p", claude, None, 1000, None, 999, 999),
        ("both", "C:/p", None, None, 1000, None, 1, 1),
    ])
    second = make_db(tmp_path / "b.db", [("both", "C:/p", None, None, 9000, None, 300, 3)])
    rows = opencode_sessions.query_token_totals([first, second], now=NOW)
    assert sorted(r["tokens"] for r in rows) == [11, 22, 303]


def test_opencode_totals_hold_while_the_database_is_unreadable(tmp_path, monkeypatch):
    db = make_db(tmp_path / "a.db", [("s", "C:/p", None, None, 1000, None, 10, 1)])
    monkeypatch.setenv("OPENCODE_STATUS_DB", str(db))
    opencode_sessions.clear_cache()
    try:
        assert opencode_sessions.query_token_totals(now=NOW)[0]["tokens"] == 11
        monkeypatch.setattr(opencode_sessions, "_read_totals", lambda path: None)
        assert opencode_sessions.query_token_totals(now=NOW + 999)[0]["tokens"] == 11
    finally:
        opencode_sessions.clear_cache()
