"""Tests for the proactive attention loop.

The rules and the rate-limiting are the whole feature, so they are exercised
directly: no thread, no tray, no real machine state. ProactiveLoop.pick is
pure, and tick only needs an injected DB and the opt-in flag stubbed.
"""

import time

import pytest

import status_store
from companion import proactive


def make_session(project="proj", status="idle", age=0.0, session_id="s1"):
    now = time.time()
    return status_store.Session(
        session_id=session_id,
        project=project,
        cwd="C:/code/" + project,
        task="",
        status=status,
        display_status=status,
        started_at=now - age,
        updated_at=now - age,
    )


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "profile.db"
    from companion.brain import memory
    memory.init_db(db_path=db)
    monkeypatch.setattr(memory, "DB_PATH", db)
    return db


def enable(monkeypatch, flag=True):
    monkeypatch.setattr(proactive.user_config, "load_raw_config",
                        lambda *a, **k: {"proactive": {"enabled": flag}})


def make_loop(temp_db, on_suggestion=None, idle=None):
    return proactive.ProactiveLoop(
        session_provider=lambda: [],
        on_suggestion=on_suggestion,
        db_path=temp_db,
        idle_provider=(lambda: idle),
    )


def test_disabled_by_default(monkeypatch, temp_db):
    monkeypatch.setattr(proactive.user_config, "load_raw_config", lambda *a, **k: {})
    loop = make_loop(temp_db)
    assert loop.tick() == proactive.RESULT_DISABLED


def test_enabled_but_nothing_to_say(monkeypatch, temp_db):
    enable(monkeypatch)
    loop = make_loop(temp_db, idle=0)
    assert loop.tick() == proactive.RESULT_NOTHING


def test_error_spike_outranks_stale_session(monkeypatch, temp_db):
    enable(monkeypatch)

    class Frustration:
        spike_threshold = 3
        error_timestamps = [proactive._now() for _ in range(3)]

    class HM:
        frustration = Frustration()

    monkeypatch.setattr("companion.health.sensor.health_manager", HM())

    stale = make_session(project="old", status="idle", age=proactive.STALE_IDLE_SECONDS + 60)
    busy = make_session(project="live", status="running", session_id="s2")
    loop = proactive.ProactiveLoop(
        session_provider=lambda: [stale, busy], db_path=temp_db, idle_provider=lambda: 0)
    suggestion = loop.pick([stale, busy], 0)
    assert suggestion.rule == proactive.ERROR_SPIKE_DEDUPE
    assert suggestion.priority == 2


def test_stale_session_rule():
    stale = make_session(project="old", status="idle", age=proactive.STALE_IDLE_SECONDS + 60)
    busy = make_session(project="live", status="running", session_id="s2")
    s = proactive._rule_stale_sessions([stale, busy], proactive._now())
    assert s is not None
    assert s.rule == "stale_session"
    assert s.project == "old"


def test_stale_session_needs_a_busy_peer():
    stale = make_session(project="old", status="idle", age=proactive.STALE_IDLE_SECONDS + 60)
    assert proactive._rule_stale_sessions([stale], proactive._now()) is None


def test_recent_idle_session_is_not_nagged():
    fresh = make_session(project="old", status="idle", age=5)
    busy = make_session(project="live", status="running", session_id="s2")
    assert proactive._rule_stale_sessions([fresh, busy], proactive._now()) is None


def test_all_idle_rule():
    s = proactive._rule_all_idle([], proactive.STALE_IDLE_SECONDS + 1)
    assert s is not None
    assert s.rule == "all_idle"
    assert s.action[1] == "clear_finished"


def test_all_idle_ignored_when_machine_in_use():
    assert proactive._rule_all_idle([], 5) is None


def test_all_idle_ignored_when_sessions_exist():
    busy = make_session(status="running")
    assert proactive._rule_all_idle([busy], proactive.STALE_IDLE_SECONDS + 1) is None


def test_tick_delivers_and_rate_limits(monkeypatch, temp_db):
    enable(monkeypatch)
    fired = []
    loop = make_loop(temp_db, on_suggestion=fired.append, idle=proactive.STALE_IDLE_SECONDS + 1)

    assert loop.tick() == proactive.RESULT_SUGGESTED
    assert len(fired) == 1
    assert fired[0].rule == "all_idle"
    # Global cooldown: an immediate second tick says nothing.
    assert loop.tick() == proactive.RESULT_NOTHING
    assert len(fired) == 1


def test_same_suggestion_deduped_after_cooldown(monkeypatch, temp_db):
    enable(monkeypatch)
    # Shrink the global cooldown so we reach the dedupe path, keep dedupe wide.
    monkeypatch.setattr(proactive, "GLOBAL_COOLDOWN_SECONDS", 0)
    fired = []
    loop = make_loop(temp_db, on_suggestion=fired.append, idle=proactive.STALE_IDLE_SECONDS + 1)

    assert loop.tick() == proactive.RESULT_SUGGESTED
    # Same observation again: deduped, not re-fired, even though cooldown passed.
    assert loop.tick() == proactive.RESULT_NOTHING
    assert len(fired) == 1


def test_delivery_failure_does_not_burn_cooldown(monkeypatch, temp_db):
    enable(monkeypatch)

    def boom(_s):
        raise RuntimeError("tray gone")

    loop = make_loop(temp_db, on_suggestion=boom, idle=proactive.STALE_IDLE_SECONDS + 1)
    # Delivery raised, so nothing was recorded; the next tick tries again.
    loop.tick()
    from companion.brain import memory
    assert memory.get_profile_value(proactive.PROFILE_LAST_FIRE_KEY, db_path=temp_db) is None


def test_session_provider_failure_is_survivable(monkeypatch, temp_db):
    enable(monkeypatch)

    def bad_provider():
        raise RuntimeError("status dir gone")

    loop = proactive.ProactiveLoop(session_provider=bad_provider, db_path=temp_db,
                                   idle_provider=lambda: 0)
    assert loop.tick() == proactive.RESULT_NOTHING


def test_suggestion_dict_shape():
    s = proactive.Suggestion("rule", "p", "title", "body", action=("Go", "kind"), priority=1)
    d = s.as_dict()
    assert d["rule"] == "rule"
    assert d["action"] == ("Go", "kind")
    assert d["priority"] == 1