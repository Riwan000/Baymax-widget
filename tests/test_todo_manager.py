"""Tests for companion.todo.TodoManager: the markdown mirror and carry-over.

Uses a temp DB and a temp notes dir so nothing touches the real notes hub.
"""

from datetime import datetime

import pytest

from companion.brain import memory
from companion.todo import TodoManager


@pytest.fixture
def manager(tmp_path):
    db_file = tmp_path / "todo.db"
    notes_dir = tmp_path / "notes"
    memory.init_db(db_path=db_file)
    return TodoManager(db_path=db_file, notes_dir=notes_dir)


def test_add_writes_markdown_mirror(manager):
    manager.add("Ship the PR", project="Rafiq-widget")
    md = manager.mirror_path().read_text(encoding="utf-8")
    assert "# To-Do" in md
    assert "Ship the PR" in md
    assert "project: Rafiq-widget" in md


def test_empty_title_is_ignored(manager):
    assert manager.add("   ") is None
    assert manager.list_todos() == []
    # No mirror is written when nothing changed.
    assert not manager.mirror_path().exists()


def test_complete_removes_from_open_and_lists_done(manager):
    todo_id = manager.add("One-off")
    assert manager.complete(todo_id) is True
    assert manager.list_todos() == []
    md = manager.mirror_path().read_text(encoding="utf-8")
    assert "- [x] One-off" in md
    assert "## Done today" in md


def test_must_win_section(manager):
    a = manager.add("Normal")
    b = manager.add("Important")
    manager.set_must_win(b)
    md = manager.mirror_path().read_text(encoding="utf-8")
    must_win_block = md.split("## Must win", 1)[1].split("## Open", 1)[0]
    assert "Important" in must_win_block
    assert "Normal" not in must_win_block


def test_must_win_placeholder_when_none(manager):
    manager.add("Only open")
    md = manager.mirror_path().read_text(encoding="utf-8")
    assert "_none picked yet_" in md


def test_recurring_section_and_carry_badge(manager):
    manager.add("Standup", recurrence="daily")
    md = manager.mirror_path().read_text(encoding="utf-8")
    assert "## Recurring" in md
    assert "(daily) Standup" in md


def test_carry_over_marks_items(manager):
    # An item from a stale date carries onto today and shows a carried badge.
    memory.add_todo("Stale", due_date="2026-01-01", db_path=manager.db_path)
    moved = manager.carry_over()
    assert moved == 1
    md = manager.mirror_path().read_text(encoding="utf-8")
    assert "carried 1x" in md


def test_todos_changed_signal_fires(manager):
    fired = []
    manager.todos_changed.connect(lambda: fired.append(1))
    manager.add("Ping")
    manager.add("Ping2")
    assert len(fired) == 2


def test_export_never_raises_on_bad_dir(tmp_path):
    # A notes_dir that cannot be created/used must be swallowed, not crash.
    db_file = tmp_path / "todo.db"
    memory.init_db(db_path=db_file)
    bad = TodoManager(db_path=db_file, notes_dir=tmp_path / "file.txt")
    (tmp_path / "file.txt").write_text("not a dir", encoding="utf-8")
    # Should return None rather than raise.
    assert bad.export_markdown() is None


def test_summary_counts(manager):
    done = manager.add("Finished")
    manager.complete(done)
    manager.add("Open")
    summary = manager.summary()
    assert summary["done_today"] == 1
    assert summary["open_today"] == 1


def test_get_todo_config_defaults_off(tmp_path):
    from companion.todo import get_todo_config
    cfg = get_todo_config(config_path=tmp_path / "missing.json")
    assert cfg["enabled"] is False
    assert cfg["recap_time"] == "18:30"
    assert cfg["quick_capture_hotkey"] == "ctrl+alt+t"
    assert cfg["markdown_path"] == ""


def test_get_todo_config_reads_section(tmp_path):
    import json
    from companion.todo import get_todo_config
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({
        "todo": {"enabled": True, "markdown_path": "C:/notes/todo.md", "recap_time": "17:00"}
    }), encoding="utf-8")
    cfg = get_todo_config(config_path=cfg_file)
    assert cfg["enabled"] is True
    assert cfg["markdown_path"] == "C:/notes/todo.md"
    assert cfg["recap_time"] == "17:00"


def test_manager_honours_markdown_path(tmp_path):
    from companion.todo import TodoManager
    db = tmp_path / "t.db"
    memory.init_db(db_path=db)
    custom = tmp_path / "custom" / "todo.md"
    m = TodoManager(db_path=db, markdown_path=custom)
    m.add("Custom path task")
    assert custom.exists()
    assert "Custom path task" in custom.read_text(encoding="utf-8")
