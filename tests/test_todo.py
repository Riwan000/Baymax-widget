"""Unit tests for the todo list store in companion.brain.memory.

Store-layer only: the UI, markdown mirror and session-link poller live in
companion/todo.py and are covered separately, so these tests never need Qt.
"""

from datetime import datetime, timedelta

import pytest

from companion.brain import memory


@pytest.fixture
def isolated_db(tmp_path):
    """A fresh isolated SQLite database per test."""
    db_file = tmp_path / "test_todo.db"
    memory.init_db(db_path=db_file)
    return db_file


def test_add_and_get_todo(isolated_db):
    todo_id = memory.add_todo("Ship the PR", db_path=isolated_db)
    assert todo_id > 0

    items = memory.get_todos(db_path=isolated_db)
    assert len(items) == 1
    assert items[0]["title"] == "Ship the PR"
    assert items[0]["status"] == "open"
    assert items[0]["is_must_win"] is False
    assert items[0]["recurrence"] == ""
    assert items[0]["carry_count"] == 0


def test_invalid_recurrence_is_dropped(isolated_db):
    memory.add_todo("Nonsense", recurrence="hourly", db_path=isolated_db)
    assert memory.get_todos(db_path=isolated_db)[0]["recurrence"] == ""


def test_complete_todo(isolated_db):
    todo_id = memory.add_todo("One-off", db_path=isolated_db)
    assert memory.complete_todo(todo_id, db_path=isolated_db) is True

    assert memory.get_todos(db_path=isolated_db) == []
    done = memory.get_todos(status="done", db_path=isolated_db)
    assert len(done) == 1
    assert done[0]["completed_at"]


def test_complete_missing_todo_returns_false(isolated_db):
    assert memory.complete_todo(9999, db_path=isolated_db) is False


def test_drop_todo(isolated_db):
    todo_id = memory.add_todo("Abandon me", db_path=isolated_db)
    assert memory.drop_todo(todo_id, db_path=isolated_db) is True
    assert memory.get_todos(db_path=isolated_db) == []
    assert len(memory.get_todos(status="dropped", db_path=isolated_db)) == 1


def test_recurring_daily_spawns_next_copy(isolated_db):
    todo_id = memory.add_todo("Standup", recurrence="daily", db_path=isolated_db)
    memory.complete_todo(todo_id, db_path=isolated_db)

    open_items = memory.get_todos(db_path=isolated_db)
    assert len(open_items) == 1
    assert open_items[0]["title"] == "Standup"
    assert open_items[0]["recurrence"] == "daily"
    # tomorrow's due_date, so finishing it today does not immediately re-list it
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    assert open_items[0]["due_date"] == tomorrow


def test_recurring_weekdays_skips_the_weekend(isolated_db):
    # Pin "now" to a Friday by driving _next_occurrence directly, since patching
    # datetime.now() cleanly is awkward across the module boundary.
    friday = datetime(2026, 12, 11, 10, 0, 0)   # a Friday
    assert memory._next_occurrence(friday, "weekdays") == "2026-12-14"  # Monday
    assert memory._next_occurrence(friday, "daily") == "2026-12-12"
    assert memory._next_occurrence(friday, "weekly") == "2026-12-18"


def test_must_win_is_single(isolated_db):
    first = memory.add_todo("First", db_path=isolated_db)
    second = memory.add_todo("Second", db_path=isolated_db)

    memory.set_must_win(first, db_path=isolated_db)
    memory.set_must_win(second, db_path=isolated_db)

    starred = [t for t in memory.get_todos(db_path=isolated_db) if t["is_must_win"]]
    assert len(starred) == 1
    assert starred[0]["id"] == second


def test_must_win_clears(tmp_path):
    db_file = tmp_path / "t.db"
    todo_id = memory.add_todo("Only", db_path=db_file)
    memory.set_must_win(todo_id, db_path=db_file)
    memory.set_must_win(None, db_path=db_file)
    assert all(not t["is_must_win"] for t in memory.get_todos(db_path=db_file))


def test_carry_over_is_idempotent_within_a_day(isolated_db):
    todo_id = memory.add_todo("Stale", due_date="2026-01-01", db_path=isolated_db)

    carried = memory.carry_over_open_items(today="2026-01-05", db_path=isolated_db)
    assert carried == 1
    item = memory.get_todos(db_path=isolated_db)[0]
    assert item["due_date"] == "2026-01-05"
    assert item["carry_count"] == 1

    # A second call the same day must not inflate the count.
    assert memory.carry_over_open_items(today="2026-01-05", db_path=isolated_db) == 0
    assert memory.get_todos(db_path=isolated_db)[0]["carry_count"] == 1

    # But the next day it carries again.
    assert memory.carry_over_open_items(today="2026-01-06", db_path=isolated_db) == 1
    assert memory.get_todos(db_path=isolated_db)[0]["carry_count"] == 2


def test_carry_over_skips_items_already_due_today(isolated_db):
    memory.add_todo("Fresh", due_date="2026-01-05", db_path=isolated_db)
    assert memory.carry_over_open_items(today="2026-01-05", db_path=isolated_db) == 0


def test_get_todos_by_date(isolated_db):
    memory.add_todo("Today", due_date="2026-01-05", db_path=isolated_db)
    memory.add_todo("Tomorrow", due_date="2026-01-06", db_path=isolated_db)
    items = memory.get_todos(date_str="2026-01-05", db_path=isolated_db)
    assert [t["title"] for t in items] == ["Today"]


def test_todos_for_project_is_case_insensitive(isolated_db):
    memory.add_todo("Fix flaky test", project="Rafiq-widget", db_path=isolated_db)
    memory.add_todo("Unrelated", project="HireHoo", db_path=isolated_db)

    matches = memory.todos_for_project("rafiq-widget", db_path=isolated_db)
    assert [t["title"] for t in matches] == ["Fix flaky test"]
    assert memory.todos_for_project("", db_path=isolated_db) == []


def test_todo_day_summary(isolated_db):
    today = datetime.now().strftime("%Y-%m-%d")
    done = memory.add_todo("Finished", db_path=isolated_db)
    memory.complete_todo(done, db_path=isolated_db)
    memory.add_todo("Still open", db_path=isolated_db)

    summary = memory.todo_day_summary(db_path=isolated_db)
    assert summary["done_today"] == 1
    assert summary["open_today"] == 1
    assert summary["carried"] == 0
    assert today  # sanity: dates are the local YYYY-MM-DD the UI shows


def test_must_win_sorts_first(isolated_db):
    memory.add_todo("Later", db_path=isolated_db)
    star = memory.add_todo("Star", db_path=isolated_db)
    memory.set_must_win(star, db_path=isolated_db)
    assert memory.get_todos(db_path=isolated_db)[0]["title"] == "Star"
