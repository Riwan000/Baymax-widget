"""Game Engine for Baymax Companion: RPG progression, leveling, quests, and persistent state.

Stores persistent save state in developer_profile.db (game_save, daily_quests, game_achievements,
game_activity_log) and maintains a JSON backup in companion/data/save_state.json so progress
survives Windows restarts, crashes, or machine reboots.
"""

from datetime import datetime, date, timedelta
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Tuple

from companion.brain import memory

DEFAULT_BACKUP_PATH = Path(__file__).resolve().parent.parent / "data" / "save_state.json"

DEFAULT_ACHIEVEMENTS = [
    {
        "id": "first_blood",
        "name": "First AI Mission",
        "description": "Complete your first AI agent turn",
        "icon": "⚔️",
    },
    {
        "id": "hydro_homie",
        "name": "Hydro Homie",
        "description": "Drink 5 glasses of water in a single day",
        "icon": "💧",
    },
    {
        "id": "hyperfocus",
        "name": "Hyperfocus",
        "description": "Maintain a 60-minute continuous focus streak",
        "icon": "🎯",
    },
    {
        "id": "consistency_king",
        "name": "Consistency King",
        "description": "Maintain a 3-day active developer streak",
        "icon": "👑",
    },
    {
        "id": "night_owl",
        "name": "Night Owl",
        "description": "Work past midnight with Baymax companion",
        "icon": "🦉",
    },
    {
        "id": "early_bird",
        "name": "Early Bird",
        "description": "Start coding session before 8:00 AM",
        "icon": "🌅",
    },
    {
        "id": "token_titan",
        "name": "Token Titan",
        "description": "Process over 100,000 LLM tokens with AI agents",
        "icon": "💎",
    },
]

DEFAULT_QUEST_TEMPLATES = [
    {
        "quest_id": "quest_water",
        "title": "Hydration Hero 💧",
        "description": "Drink 4 glasses of water today",
        "target": 4,
        "xp_reward": 50,
    },
    {
        "quest_id": "quest_focus",
        "title": "Deep Work Sprint ⚡",
        "description": "Log 45 minutes of focused coding",
        "target": 45,
        "xp_reward": 60,
    },
    {
        "quest_id": "quest_breaks",
        "title": "Ergo Discipline 🧘",
        "description": "Take 2 posture or eye-strain breaks",
        "target": 2,
        "xp_reward": 50,
    },
    {
        "quest_id": "quest_ai",
        "title": "Agent Commander 🤖",
        "description": "Coordinate 5 AI agent coding turns",
        "target": 5,
        "xp_reward": 50,
    },
]


def calculate_xp_for_level(level: int) -> int:
    """Returns XP needed to go from level to level + 1."""
    return 100 + max(0, (level - 1) * 50)


def title_for_level(level: int) -> str:
    if level < 3:
        return "Junior Intern 🐣"
    if level < 6:
        return "Code Scout 🏕️"
    if level < 10:
        return "Terminal Wizard 🧙‍♂️"
    if level < 15:
        return "Agent Commander 🤖"
    if level < 20:
        return "Silicon Alchemist ⚡"
    return "Baymax Chief Architect 🛡️"


class GameEngine:
    def __init__(self, db_path: Optional[Path] = None, backup_path: Optional[Path] = None):
        self.db_path = db_path or memory.DB_PATH
        self.backup_path = backup_path or DEFAULT_BACKUP_PATH
        self._lock = threading.Lock()

        # In-memory cached stats
        self.level: int = 1
        self.current_xp: int = 0
        self.total_xp: int = 0
        self.baymax_hp: int = 100
        self.baymax_energy: int = 100
        self.streak_days: int = 1
        self.last_active_date: str = date.today().isoformat()
        self.title: str = "Junior Intern 🐣"

        # Initialize schema and data
        self._ensure_db()
        self.load()

    def _get_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_db(self) -> None:
        memory.init_db(self.db_path)
        with self._lock:
            conn = self._get_connection()
            cur = conn.cursor()

            # Seed default achievements if missing
            for ach in DEFAULT_ACHIEVEMENTS:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO game_achievements (id, name, description, icon, is_unlocked)
                    VALUES (?, ?, ?, ?, 0)
                    """,
                    (ach["id"], ach["name"], ach["description"], ach["icon"]),
                )
            conn.commit()
            conn.close()

    @property
    def xp_needed(self) -> int:
        return calculate_xp_for_level(self.level)

    @property
    def xp_progress_ratio(self) -> float:
        needed = self.xp_needed
        return min(1.0, max(0.0, self.current_xp / float(needed))) if needed > 0 else 1.0

    def load(self) -> None:
        """Loads game state from SQLite or backup JSON and checks for daily rollover."""
        with self._lock:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute("SELECT level, current_xp, total_xp, baymax_hp, baymax_energy, streak_days, last_active_date, title FROM game_save WHERE id = 1")
            row = cur.fetchone()

            today_str = date.today().isoformat()

            if row:
                self.level = int(row["level"])
                self.current_xp = int(row["current_xp"])
                self.total_xp = int(row["total_xp"])
                self.baymax_hp = int(row["baymax_hp"])
                self.baymax_energy = int(row["baymax_energy"])
                self.streak_days = int(row["streak_days"])
                self.last_active_date = str(row["last_active_date"] or today_str)
                self.title = str(row["title"] or title_for_level(self.level))
            else:
                # First run or empty DB: insert initial row
                cur.execute(
                    """
                    INSERT INTO game_save (id, level, current_xp, total_xp, baymax_hp, baymax_energy, streak_days, last_active_date, title)
                    VALUES (1, 1, 0, 0, 100, 100, 1, ?, 'Junior Intern 🐣')
                    """,
                    (today_str,),
                )
                conn.commit()

            # Daily rollover check
            if self.last_active_date != today_str:
                try:
                    last_date = date.fromisoformat(self.last_active_date)
                    yesterday = date.today() - timedelta(days=1)
                    if last_date == yesterday:
                        # Continued streak
                        self.streak_days += 1
                        if self.streak_days >= 3:
                            self._unlock_achievement_locked(cur, "consistency_king")
                    elif last_date < yesterday:
                        # Streak broken
                        self.streak_days = 1
                except Exception:
                    self.streak_days = 1

                self.last_active_date = today_str
                # Partially restore HP and Energy for the new day
                self.baymax_hp = min(100, self.baymax_hp + 30)
                self.baymax_energy = 100

                cur.execute(
                    """
                    UPDATE game_save SET streak_days = ?, last_active_date = ?, baymax_hp = ?, baymax_energy = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = 1
                    """,
                    (self.streak_days, self.last_active_date, self.baymax_hp, self.baymax_energy),
                )
                conn.commit()

            # Ensure today's daily quests exist
            self._ensure_daily_quests_locked(cur, today_str)
            conn.commit()
            conn.close()

            # Write backup JSON
            self._write_backup_json()

    def _ensure_daily_quests_locked(self, cur: sqlite3.Cursor, today_str: str) -> None:
        for q in DEFAULT_QUEST_TEMPLATES:
            cur.execute(
                """
                INSERT OR IGNORE INTO daily_quests (date, quest_id, title, description, target, progress, completed, xp_reward)
                VALUES (?, ?, ?, ?, ?, 0, 0, ?)
                """,
                (today_str, q["quest_id"], q["title"], q["description"], q["target"], q["xp_reward"]),
            )

    def _write_backup_json(self) -> None:
        try:
            self.backup_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "level": self.level,
                "current_xp": self.current_xp,
                "total_xp": self.total_xp,
                "baymax_hp": self.baymax_hp,
                "baymax_energy": self.baymax_energy,
                "streak_days": self.streak_days,
                "last_active_date": self.last_active_date,
                "title": self.title,
                "saved_at": datetime.now().isoformat(),
            }
            self.backup_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def save(self) -> None:
        """Saves current state to SQLite and backup JSON."""
        with self._lock:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE game_save
                SET level = ?, current_xp = ?, total_xp = ?, baymax_hp = ?, baymax_energy = ?,
                    streak_days = ?, last_active_date = ?, title = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
                """,
                (
                    self.level,
                    self.current_xp,
                    self.total_xp,
                    self.baymax_hp,
                    self.baymax_energy,
                    self.streak_days,
                    self.last_active_date,
                    self.title,
                ),
            )
            conn.commit()
            conn.close()
            self._write_backup_json()

    def add_xp(self, amount: int, reason: str) -> bool:
        """Adds XP, handles level-up, logs event, and saves. Returns True if leveled up."""
        if amount <= 0:
            return False

        leveled_up = False
        with self._lock:
            self.current_xp += amount
            self.total_xp += amount

            # Level-up loop in case large XP crosses multiple levels
            while True:
                needed = calculate_xp_for_level(self.level)
                if self.current_xp >= needed:
                    self.current_xp -= needed
                    self.level += 1
                    self.title = title_for_level(self.level)
                    leveled_up = True
                    # Full heal on level-up
                    self.baymax_hp = 100
                    self.baymax_energy = 100
                    self._log_event_locked("level_up", f"Leveled up to Level {self.level}: {self.title}! 🎉", xp_gained=0)
                else:
                    break

            self._log_event_locked("xp_gain", f"+{amount} XP: {reason}", xp_gained=amount)

            # Persist
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE game_save
                SET level = ?, current_xp = ?, total_xp = ?, baymax_hp = ?, baymax_energy = ?, title = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
                """,
                (self.level, self.current_xp, self.total_xp, self.baymax_hp, self.baymax_energy, self.title),
            )
            conn.commit()
            conn.close()
            self._write_backup_json()

        return leveled_up

    def adjust_hp(self, delta: int, reason: str = "") -> int:
        """Adjusts Baymax HP (clamped 0-100)."""
        with self._lock:
            old = self.baymax_hp
            self.baymax_hp = max(0, min(100, self.baymax_hp + delta))
            if old != self.baymax_hp and reason:
                sign = "+" if delta > 0 else ""
                self._log_event_locked("hp_change", f"Baymax HP {sign}{delta}% ({reason})")

            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute("UPDATE game_save SET baymax_hp = ? WHERE id = 1", (self.baymax_hp,))
            conn.commit()
            conn.close()
            self._write_backup_json()
            return self.baymax_hp

    def adjust_energy(self, delta: int, reason: str = "") -> int:
        """Adjusts Baymax Battery/Energy (clamped 0-100)."""
        with self._lock:
            old = self.baymax_energy
            self.baymax_energy = max(0, min(100, self.baymax_energy + delta))
            if old != self.baymax_energy and reason:
                sign = "+" if delta > 0 else ""
                self._log_event_locked("energy_change", f"Baymax Energy {sign}{delta}% ({reason})")

            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute("UPDATE game_save SET baymax_energy = ? WHERE id = 1", (self.baymax_energy,))
            conn.commit()
            conn.close()
            self._write_backup_json()
            return self.baymax_energy

    def advance_quest(self, quest_id: str, amount: int = 1) -> bool:
        """Increments a daily quest's progress. If completed, awards quest XP. Returns True if just completed."""
        today_str = date.today().isoformat()
        just_completed = False

        with self._lock:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                "SELECT title, target, progress, completed, xp_reward FROM daily_quests WHERE date = ? AND quest_id = ?",
                (today_str, quest_id),
            )
            row = cur.fetchone()
            if not row:
                conn.close()
                return False

            if row["completed"]:
                conn.close()
                return False

            new_prog = min(row["target"], row["progress"] + amount)
            completed = 1 if new_prog >= row["target"] else 0

            cur.execute(
                "UPDATE daily_quests SET progress = ?, completed = ? WHERE date = ? AND quest_id = ?",
                (new_prog, completed, today_str, quest_id),
            )
            conn.commit()

            if completed:
                just_completed = True
                xp = row["xp_reward"]
                self._log_event_locked("quest_complete", f"Quest Complete: {row['title']} (+{xp} XP) 🏆", xp_gained=xp)
                # Apply XP while already in lock
                self.current_xp += xp
                self.total_xp += xp
                while True:
                    needed = calculate_xp_for_level(self.level)
                    if self.current_xp >= needed:
                        self.current_xp -= needed
                        self.level += 1
                        self.title = title_for_level(self.level)
                        self.baymax_hp = 100
                        self.baymax_energy = 100
                        self._log_event_locked("level_up", f"Leveled up to Level {self.level}: {self.title}! 🎉")
                    else:
                        break
                cur.execute(
                    "UPDATE game_save SET level = ?, current_xp = ?, total_xp = ?, baymax_hp = ?, baymax_energy = ?, title = ? WHERE id = 1",
                    (self.level, self.current_xp, self.total_xp, self.baymax_hp, self.baymax_energy, self.title),
                )
                conn.commit()

            conn.close()
            self._write_backup_json()

        return just_completed

    def unlock_achievement(self, achievement_id: str) -> bool:
        """Unlocks an achievement if not already unlocked. Awards 50 XP bonus."""
        with self._lock:
            conn = self._get_connection()
            cur = conn.cursor()
            unlocked = self._unlock_achievement_locked(cur, achievement_id)
            conn.commit()
            conn.close()
            if unlocked:
                self._write_backup_json()
            return unlocked

    def _unlock_achievement_locked(self, cur: sqlite3.Cursor, achievement_id: str) -> bool:
        cur.execute("SELECT name, is_unlocked FROM game_achievements WHERE id = ?", (achievement_id,))
        row = cur.fetchone()
        if not row or row["is_unlocked"]:
            return False

        cur.execute(
            "UPDATE game_achievements SET is_unlocked = 1, unlocked_at = CURRENT_TIMESTAMP WHERE id = ?",
            (achievement_id,),
        )
        self._log_event_locked("achievement", f"Achievement Unlocked: {row['name']}! 🏆 (+75 XP)", xp_gained=75)
        self.current_xp += 75
        self.total_xp += 75
        needed = calculate_xp_for_level(self.level)
        if self.current_xp >= needed:
            self.current_xp -= needed
            self.level += 1
            self.title = title_for_level(self.level)
        cur.execute(
            "UPDATE game_save SET level = ?, current_xp = ?, total_xp = ?, title = ? WHERE id = 1",
            (self.level, self.current_xp, self.total_xp, self.title),
        )
        return True

    def _log_event_locked(self, event_type: str, description: str, xp_gained: int = 0) -> None:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO game_activity_log (event_type, description, xp_gained) VALUES (?, ?, ?)",
                (event_type, description, xp_gained),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass

    def log_event(self, event_type: str, description: str, xp_gained: int = 0) -> None:
        with self._lock:
            self._log_event_locked(event_type, description, xp_gained)

    def get_recent_logs(self, limit: int = 20) -> List[Dict[str, Any]]:
        conn = self._get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT id, timestamp, event_type, description, xp_gained FROM game_activity_log ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        rows = cur.fetchall()
        conn.close()
        return [
            {
                "id": r["id"],
                "timestamp": r["timestamp"],
                "event_type": r["event_type"],
                "description": r["description"],
                "xp_gained": r["xp_gained"],
            }
            for r in rows
        ]

    def get_daily_quests(self) -> List[Dict[str, Any]]:
        today_str = date.today().isoformat()
        with self._lock:
            conn = self._get_connection()
            cur = conn.cursor()
            self._ensure_daily_quests_locked(cur, today_str)
            cur.execute(
                "SELECT quest_id, title, description, target, progress, completed, xp_reward FROM daily_quests WHERE date = ? ORDER BY quest_id",
                (today_str,),
            )
            rows = cur.fetchall()
            conn.commit()
            conn.close()
        return [
            {
                "id": r["quest_id"],
                "title": r["title"],
                "description": r["description"],
                "target": r["target"],
                "progress": r["progress"],
                "completed": bool(r["completed"]),
                "xp_reward": r["xp_reward"],
            }
            for r in rows
        ]

    def get_achievements(self) -> List[Dict[str, Any]]:
        conn = self._get_connection()
        cur = conn.cursor()
        cur.execute("SELECT id, name, description, icon, is_unlocked, unlocked_at FROM game_achievements ORDER BY is_unlocked DESC, id ASC")
        rows = cur.fetchall()
        conn.close()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "description": r["description"],
                "icon": r["icon"],
                "unlocked": bool(r["is_unlocked"]),
                "unlocked_at": r["unlocked_at"],
            }
            for r in rows
        ]

    def get_state(self) -> Dict[str, Any]:
        """Returns snapshot of current player & companion state."""
        return {
            "level": self.level,
            "title": self.title,
            "current_xp": self.current_xp,
            "xp_needed": self.xp_needed,
            "xp_progress_ratio": self.xp_progress_ratio,
            "total_xp": self.total_xp,
            "baymax_hp": self.baymax_hp,
            "baymax_energy": self.baymax_energy,
            "streak_days": self.streak_days,
            "last_active_date": self.last_active_date,
            "daily_quests": self.get_daily_quests(),
            "achievements": self.get_achievements(),
        }


_engine_instance: Optional[GameEngine] = None
_engine_lock = threading.Lock()


def get_game_engine(db_path: Optional[Path] = None) -> GameEngine:
    global _engine_instance
    with _engine_lock:
        if _engine_instance is None:
            _engine_instance = GameEngine(db_path=db_path)
        return _engine_instance
