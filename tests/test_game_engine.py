"""Unit tests for the Baymax Game Companion Engine."""

from datetime import date, timedelta
import json
import pytest

from companion.brain import memory
from companion.game.engine import GameEngine, calculate_xp_for_level, title_for_level


@pytest.fixture
def test_game(tmp_path):
    """Provides a fresh isolated GameEngine instance with temp DB and backup path."""
    test_db = tmp_path / "test_game.db"
    test_backup = tmp_path / "save_backup.json"
    memory.init_db(test_db)
    engine = GameEngine(db_path=test_db, backup_path=test_backup)
    return engine


def test_initial_game_state(test_game):
    assert test_game.level == 1
    assert test_game.current_xp == 0
    assert test_game.total_xp == 0
    assert test_game.baymax_hp == 100
    assert test_game.baymax_energy == 100
    assert test_game.streak_days == 1
    assert test_game.title == "Junior Intern 🐣"
    assert test_game.xp_needed == 100
    assert test_game.xp_progress_ratio == 0.0

    # Verify backup JSON was written
    assert test_game.backup_path.exists()
    backup = json.loads(test_game.backup_path.read_text(encoding="utf-8"))
    assert backup["level"] == 1


def test_xp_gain_and_level_up(test_game):
    # Add 40 XP -> no level up
    leveled = test_game.add_xp(40, "Completed deep work")
    assert leveled is False
    assert test_game.current_xp == 40
    assert test_game.total_xp == 40
    assert test_game.level == 1

    # Add 70 XP -> total 110 XP. Needs 100 for Lv 2 -> leaves 10 XP in Lv 2
    leveled = test_game.add_xp(70, "Approved AI command")
    assert leveled is True
    assert test_game.level == 2
    assert test_game.current_xp == 10
    assert test_game.total_xp == 110
    assert test_game.title == "Junior Intern 🐣"

    # Add 300 XP -> crosses Lv 2 (needs 150) and reaches Lv 3
    leveled = test_game.add_xp(300, "Big project milestone")
    assert leveled is True
    assert test_game.level >= 3
    assert test_game.title == "Code Scout 🏕️"


def test_hp_and_energy_clamping(test_game):
    # Drop HP
    new_hp = test_game.adjust_hp(-30, "Late night coding")
    assert new_hp == 70
    assert test_game.baymax_hp == 70

    # Heal HP past 100 -> clamped at 100
    new_hp = test_game.adjust_hp(50, "Drank water and rested")
    assert new_hp == 100
    assert test_game.baymax_hp == 100

    # Drop energy past 0 -> clamped at 0
    new_energy = test_game.adjust_energy(-150, "Intense workload")
    assert new_energy == 0
    assert test_game.baymax_energy == 0


def test_daily_quests_advancement_and_completion(test_game):
    quests = test_game.get_daily_quests()
    assert len(quests) >= 4

    # Advance water quest
    water_q = next(q for q in quests if q["id"] == "quest_water")
    assert water_q["progress"] == 0
    assert water_q["completed"] is False

    # Drink 2 glasses
    completed = test_game.advance_quest("quest_water", 2)
    assert completed is False
    q_now = next(q for q in test_game.get_daily_quests() if q["id"] == "quest_water")
    assert q_now["progress"] == 2
    assert q_now["completed"] is False

    # Drink remaining 2 glasses -> completed and awards XP
    xp_before = test_game.total_xp
    completed = test_game.advance_quest("quest_water", 2)
    assert completed is True
    q_now = next(q for q in test_game.get_daily_quests() if q["id"] == "quest_water")
    assert q_now["completed"] is True
    assert test_game.total_xp > xp_before


def test_achievements_unlock(test_game):
    # Unlock 'first_blood'
    unlocked = test_game.unlock_achievement("first_blood")
    assert unlocked is True

    # Re-unlocking should return False (already unlocked)
    unlocked_again = test_game.unlock_achievement("first_blood")
    assert unlocked_again is False

    achievements = test_game.get_achievements()
    fb = next(a for a in achievements if a["id"] == "first_blood")
    assert fb["unlocked"] is True


def test_persistence_across_reboot(tmp_path):
    test_db = tmp_path / "persistent_game.db"
    test_backup = tmp_path / "save_backup.json"
    memory.init_db(test_db)

    # 1. First session
    engine1 = GameEngine(db_path=test_db, backup_path=test_backup)
    engine1.add_xp(220, "Major coding session")
    engine1.adjust_hp(-10, "Ignored eye break")
    engine1.advance_quest("quest_breaks", 1)
    engine1.save()

    lvl = engine1.level
    xp = engine1.current_xp
    total = engine1.total_xp
    hp = engine1.baymax_hp

    # 2. Simulate PC reboot: new GameEngine instance reading same DB
    engine2 = GameEngine(db_path=test_db, backup_path=test_backup)
    assert engine2.level == lvl
    assert engine2.current_xp == xp
    assert engine2.total_xp == total
    assert engine2.baymax_hp == hp

    # Quests progress also restored
    breaks_q = next(q for q in engine2.get_daily_quests() if q["id"] == "quest_breaks")
    assert breaks_q["progress"] == 1


def test_daily_streak_increment_on_next_day(tmp_path):
    test_db = tmp_path / "streak_test.db"
    test_backup = tmp_path / "streak_backup.json"
    memory.init_db(test_db)

    engine = GameEngine(db_path=test_db, backup_path=test_backup)
    assert engine.streak_days == 1

    # Simulate that yesterday was the last active date
    yesterday_str = (date.today() - timedelta(days=1)).isoformat()
    conn = engine._get_connection()
    conn.execute("UPDATE game_save SET last_active_date = ?, streak_days = 2 WHERE id = 1", (yesterday_str,))
    conn.commit()
    conn.close()

    # Re-initialize engine as if computer booted today
    engine_today = GameEngine(db_path=test_db, backup_path=test_backup)
    assert engine_today.streak_days == 3  # Continued streak!
    assert engine_today.last_active_date == date.today().isoformat()
