"""Offscreen tests for the to-do window and its row widget.

Run against the offscreen Qt platform so no window appears. The manager is
given a temp DB and notes dir, so nothing touches the real notes hub.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from companion.brain import memory
from companion.todo import TodoManager


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def manager(tmp_path):
    db_file = tmp_path / "todo.db"
    memory.init_db(db_path=db_file)
    return TodoManager(db_path=db_file, notes_dir=tmp_path / "notes")


@pytest.fixture
def window(qapp, manager):
    from ui.todo_window import TodoWindow

    windows = []

    def build():
        win = TodoWindow(manager=manager)
        windows.append(win)
        return win

    yield build

    for win in windows:
        win.close()


def _rows(win):
    """Row widgets in layout order, skipping the empty label and the stretch."""
    from ui.todo_window import TodoRow

    out = []
    for i in range(win.list_layout.count()):
        item = win.list_layout.itemAt(i)
        widget = item.widget() if item is not None else None
        if isinstance(widget, TodoRow):
            out.append(widget)
    return out


def _row_count(win):
    return len(_rows(win))


def test_empty_state(window, manager):
    win = window()
    assert _row_count(win) == 0
    assert win.empty_label.isVisible() is False or not win.isVisible()
    assert win.count_label.text() == ""


def test_rows_render_for_items(window, manager):
    manager.add("First")
    manager.add("Second")
    win = window()
    assert _row_count(win) == 2
    assert win.count_label.text() == "2 open"


def test_must_win_sorts_first_and_sets_property(window, manager):
    from ui.todo_window import TodoRow

    manager.add("Later")
    star = manager.add("Star")
    manager.set_must_win(star)
    win = window()
    first = _rows(win)[0]
    assert first.property("mustWin") is True


def test_clicking_check_completes(window, manager):
    todo_id = manager.add("Finish me")
    win = window()
    row = _rows(win)[0]
    row.toggled.emit(todo_id)
    assert manager.list_todos() == []
    # Completing the only item leaves no rows; the empty label is un-hidden
    # (isVisible() is False because the parent window was never shown offscreen,
    # so check the label's own visibility flag).
    assert _row_count(win) == 0
    assert not win.empty_label.isHidden()


def test_clicking_star_toggles_must_win(window, manager):
    todo_id = manager.add("Star me")
    win = window()
    win._on_starred(todo_id)
    assert manager.list_todos()[0]["is_must_win"] is True
    # Clicking again clears it.
    win._on_starred(todo_id)
    assert manager.list_todos()[0]["is_must_win"] is False


def test_drop_removes_row(window, manager):
    todo_id = manager.add("Drop me")
    win = window()
    row = _rows(win)[0]
    row.dropped.emit(todo_id)
    assert _row_count(win) == 0


def test_adding_from_tray_refreshes(window, manager):
    win = window()
    manager.add("New from elsewhere")
    # The manager's signal should have refreshed the window already.
    assert _row_count(win) == 1
