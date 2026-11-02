"""Unit tests for the native PySide6 GameWindow."""

import pytest
from PySide6.QtWidgets import QApplication

from companion.brain import memory
from companion.game.engine import GameEngine
from ui.game_window import GameWindow


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def isolated_game_window(qapp, tmp_path, monkeypatch):
    test_db = tmp_path / "game_ui_test.db"
    test_backup = tmp_path / "save_backup.json"
    memory.init_db(test_db)
    monkeypatch.setattr(memory, "DB_PATH", test_db)

    engine = GameEngine(db_path=test_db, backup_path=test_backup)
    from companion.game import engine as engine_mod
    monkeypatch.setattr(engine_mod, "_engine_instance", engine)

    win = GameWindow()
    yield win
    win.close()
    win.deleteLater()
    QApplication.processEvents()


def test_game_window_initialization(isolated_game_window):
    win = isolated_game_window
    assert win.windowTitle() == "Baymax Game Companion 🎮"
    assert win.tabs.count() == 4
    assert "LVL 1" in win.level_badge.text()
    assert "100 / 100 HP" in win.hp_value_label.text()
    assert "100 / 100 Energy" in win.energy_value_label.text()


def test_game_window_actions(isolated_game_window):
    win = isolated_game_window
    initial_total_xp = win.game.total_xp

    # Drink water action
    win._action_drink_water()
    assert win.game.total_xp > initial_total_xp

    # Take break action
    win._action_take_break()
    assert "Took healthy 5m break" in win.game.get_recent_logs()[0]["description"]

    # Pet Baymax action
    win._action_pet_baymax()
    assert "Balalala~" in win.game.get_recent_logs()[0]["description"]


def test_game_window_openrouter_ui(isolated_game_window, monkeypatch):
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
    win = isolated_game_window
    assert hasattr(win, "hud_openrouter_badge")
    assert hasattr(win, "val_or_rem")
    win._refresh_openrouter()
    assert "$1.02" in win.hud_openrouter_badge.text()
    assert win.val_or_rem.text() == "$1.02"
    assert win.val_or_used.text() == "$8.98"
    assert win.val_or_tot.text() == "$10.00"

