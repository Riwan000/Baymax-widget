"""SQLite memory storage for Baymax: Developer DNA, prompts, sleep, and health vitals.

Uses stdlib sqlite3 to ensure zero external dependencies for local state.
Stored in companion/data/developer_profile.db.
"""

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "developer_profile.db"


def get_connection(db_path=None):
    """Opens db_path, or the live DB_PATH when none is given."""
    if db_path is None:
        db_path = DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path=None):
    """Creates the tables if they do not already exist."""
    conn = get_connection(db_path)
    cur = conn.cursor()

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS dev_dna (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,       -- 'language', 'framework', 'tool', 'convention'
        name TEXT NOT NULL UNIQUE,
        confidence REAL DEFAULT 1.0,
        detected_from TEXT,           -- e.g. 'requirements.txt', 'imports'
        last_used TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS prompt_vault (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prompt_text TEXT NOT NULL,
        refined_from_id INTEGER,
        accepted_diff TEXT,
        quality_tag TEXT DEFAULT 'standard',  -- 'standard', 'high_quality', 'correction'
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (refined_from_id) REFERENCES prompt_vault(id)
    );

    CREATE TABLE IF NOT EXISTS circadian_sleep (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT UNIQUE NOT NULL,     -- 'YYYY-MM-DD'
        wake_time TEXT,               -- 'HH:MM:SS'
        sleep_time TEXT,              -- 'HH:MM:SS'
        duration_hours REAL,
        deficit_flag INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS health_vitals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        focus_mins INTEGER DEFAULT 0,
        fatigue_score INTEGER,         -- 1 to 10
        water_logged INTEGER DEFAULT 0,
        breaks_count INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS error_resolutions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        error_traceback TEXT NOT NULL,
        resolution_diff TEXT,
        tool_source TEXT,             -- 'claude', 'antigravity', 'manual'
        is_verified INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS user_profile (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS user_facts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,       -- 'identity', 'hardware', 'habit', 'preference', 'project'
        fact TEXT NOT NULL UNIQUE,
        source TEXT,                  -- 'git', 'system', 'history.csv', 'chat'
        confidence REAL DEFAULT 1.0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS game_save (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        level INTEGER DEFAULT 1,
        current_xp INTEGER DEFAULT 0,
        total_xp INTEGER DEFAULT 0,
        baymax_hp INTEGER DEFAULT 100,
        baymax_energy INTEGER DEFAULT 100,
        streak_days INTEGER DEFAULT 1,
        last_active_date TEXT,
        title TEXT DEFAULT 'Junior Intern 🐣',
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS game_achievements (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        icon TEXT NOT NULL,
        unlocked_at TIMESTAMP,
        is_unlocked INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS daily_quests (
        date TEXT NOT NULL,
        quest_id TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        target INTEGER NOT NULL,
        progress INTEGER DEFAULT 0,
        completed INTEGER DEFAULT 0,
        xp_reward INTEGER NOT NULL,
        PRIMARY KEY (date, quest_id)
    );

    CREATE TABLE IF NOT EXISTS game_activity_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        event_type TEXT NOT NULL,
        description TEXT NOT NULL,
        xp_gained INTEGER DEFAULT 0
    );
    """)

    conn.commit()
    conn.close()


def record_dna_item(category, name, detected_from="scan", confidence=1.0, db_path=None):
    """Upserts a language, framework, or tool into the developer profile."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO dev_dna (category, name, confidence, detected_from, last_used)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(name) DO UPDATE SET
            confidence = MAX(confidence, excluded.confidence),
            last_used = CURRENT_TIMESTAMP
    """, (category, name, confidence, detected_from))
    conn.commit()
    conn.close()


def get_dev_dna_profile(db_path=None):
    """Returns a dictionary categorizing all discovered developer traits."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT category, name, confidence FROM dev_dna ORDER BY last_used DESC")
    rows = cur.fetchall()
    conn.close()

    profile = {"languages": [], "frameworks": [], "tools": [], "conventions": []}
    for row in rows:
        cat = row["category"] + "s"
        if cat in profile:
            profile[cat].append(row["name"])
        else:
            profile[cat] = [row["name"]]
    return profile


def log_sleep_wake(date_str, wake_time=None, sleep_time=None, duration_hours=None, db_path=None):
    """Records daily wake/sleep cycle timestamps."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO circadian_sleep (date, wake_time, sleep_time, duration_hours)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(date) DO UPDATE SET
            wake_time = COALESCE(excluded.wake_time, wake_time),
            sleep_time = COALESCE(excluded.sleep_time, sleep_time),
            duration_hours = COALESCE(excluded.duration_hours, duration_hours)
    """, (date_str, wake_time, sleep_time, duration_hours))
    conn.commit()
    conn.close()


def get_latest_sleep(db_path=None):
    """Fetches the most recent circadian sleep entry."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT date, wake_time, sleep_time, duration_hours FROM circadian_sleep ORDER BY date DESC LIMIT 1")
    row = cur.fetchone()
    conn.close()
    if row:
        return {
            "date": row["date"],
            "wake_time": row["wake_time"],
            "sleep_time": row["sleep_time"],
            "rest_hours": row["duration_hours"],
        }
    return None


def log_health_vitals(focus_mins=0, fatigue_score=None, water_logged=0, breaks_count=0, db_path=None):
    """Logs health vitals check-in."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO health_vitals (focus_mins, fatigue_score, water_logged, breaks_count)
        VALUES (?, ?, ?, ?)
    """, (focus_mins, fatigue_score, water_logged, breaks_count))
    conn.commit()
    conn.close()


def save_prompt_turn(prompt_text, refined_from_id=None, accepted_diff=None, quality_tag="standard", db_path=None):
    """Saves a prompt turn to the prompt vault for few-shot learning / LoRA dataset."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO prompt_vault (prompt_text, refined_from_id, accepted_diff, quality_tag)
        VALUES (?, ?, ?, ?)
    """, (prompt_text, refined_from_id, accepted_diff, quality_tag))
    row_id = cur.lastrowid
    conn.commit()
    conn.close()
    return row_id


def set_profile_value(key, value, db_path=None):
    """Upserts a single key-value fact into user_profile."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO user_profile (key, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = CURRENT_TIMESTAMP
    """, (key, str(value)))
    conn.commit()
    conn.close()


def get_profile_value(key, default=None, db_path=None):
    """Retrieves a single profile value by key."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT value FROM user_profile WHERE key = ?", (key,))
    row = cur.fetchone()
    conn.close()
    return row["value"] if row else default


def get_full_profile(db_path=None):
    """Retrieves the full dictionary of user_profile facts."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT key, value FROM user_profile")
    rows = cur.fetchall()
    conn.close()
    return {row["key"]: row["value"] for row in rows}


def add_user_fact(category, fact, source="scan", confidence=1.0, db_path=None):
    """Upserts a natural language learned fact about the user."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO user_facts (category, fact, source, confidence, created_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(fact) DO UPDATE SET
            confidence = MAX(confidence, excluded.confidence)
    """, (category, fact, source, confidence))
    conn.commit()
    conn.close()


def get_user_facts(category=None, db_path=None):
    """Retrieves list of all learned facts about the user."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    if category:
        cur.execute("SELECT id, category, fact, source FROM user_facts WHERE category = ? ORDER BY created_at DESC", (category,))
    else:
        cur.execute("SELECT id, category, fact, source FROM user_facts ORDER BY category, created_at DESC")
    rows = cur.fetchall()
    conn.close()
    return [{"id": row["id"], "category": row["category"], "fact": row["fact"], "source": row["source"]} for row in rows]


def delete_user_fact(fact_id, db_path=None):
    """Deletes a learned fact by id. Returns True if a row was removed."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("DELETE FROM user_facts WHERE id = ?", (fact_id,))
    removed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return removed


def get_sleep_history(days=14, db_path=None):
    """Returns the most recent sleep entries, oldest first (for charting)."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT date, wake_time, sleep_time, duration_hours FROM circadian_sleep ORDER BY date DESC LIMIT ?",
        (days,),
    )
    rows = cur.fetchall()
    conn.close()
    return [
        {
            "date": row["date"],
            "wake_time": row["wake_time"],
            "sleep_time": row["sleep_time"],
            "rest_hours": row["duration_hours"],
        }
        for row in reversed(rows)
    ]


def get_fatigue_history(limit=20, db_path=None):
    """Returns recent self-reported fatigue scores, oldest first."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT timestamp, fatigue_score FROM health_vitals WHERE fatigue_score IS NOT NULL ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = cur.fetchall()
    conn.close()
    return [{"timestamp": row["timestamp"], "score": row["fatigue_score"]} for row in reversed(rows)]
