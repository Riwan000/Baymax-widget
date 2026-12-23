"""SQLite memory storage for Rafiq: Developer DNA, prompts, sleep, and health vitals.

Uses stdlib sqlite3 to ensure zero external dependencies for local state.
Stored in companion/data/developer_profile.db.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "developer_profile.db"
TELEMETRY_RETENTION_DAYS = 30


def get_connection(db_path=None):
    """Opens db_path, or the live DB_PATH when none is given.

    Every function here takes db_path=None and lets it resolve in this one
    place, at call time. They used to default to db_path=DB_PATH, which Python
    evaluates once at import: tests that monkeypatched DB_PATH were silently
    ignored and wrote fake fatigue scores into the developer's real profile."""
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

    CREATE TABLE IF NOT EXISTS todo_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        project TEXT,                 -- optional project name; links the item to a live session
        status TEXT DEFAULT 'open',   -- 'open' | 'done' | 'dropped'
        is_must_win INTEGER DEFAULT 0,-- the single "must win" pick for its day
        recurrence TEXT DEFAULT '',   -- '' | 'daily' | 'weekdays' | 'weekly'
        carry_count INTEGER DEFAULT 0,-- how many days this open item has rolled forward
        due_date TEXT,                -- 'YYYY-MM-DD' the item currently belongs to
        last_carried_date TEXT,       -- guard so an item carries at most once per day
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS work_journals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        duration_minutes INTEGER DEFAULT 45,
        title TEXT,
        notes TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS architecture_ideas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        concept TEXT NOT NULL,
        implementation_plan TEXT,
        source_file TEXT,
        status TEXT DEFAULT 'idea',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS code_snippets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        language TEXT NOT NULL,
        code TEXT NOT NULL,
        explanation TEXT,
        tags TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS developer_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        tags TEXT DEFAULT '',
        source TEXT DEFAULT 'rafiq',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    -- Session learner bookkeeping (companion/session_learner.py). progress is a
    -- byte offset into the transcript; fingerprint is "<n>:<sha1 of first n bytes>"
    -- so a rewritten file is noticed; last_mtime lets an unchanged file be skipped
    -- without opening it.
    CREATE TABLE IF NOT EXISTS session_learn_state (
        session_id TEXT PRIMARY KEY,
        tool TEXT NOT NULL,
        transcript_path TEXT NOT NULL,
        progress INTEGER NOT NULL DEFAULT 0,
        fingerprint TEXT DEFAULT '',
        last_mtime REAL DEFAULT 0,
        last_summary_at TIMESTAMP
    );

    -- Prompts already summarized, global rather than per session because a
    -- resumed session copies old history (same prompt uuids) into a new file.
    CREATE TABLE IF NOT EXISTS session_learn_seen (
        prompt_key TEXT PRIMARY KEY
    );

    CREATE TABLE IF NOT EXISTS electricity_daily_ledger (
        date TEXT PRIMARY KEY,
        wall_ac_wh REAL DEFAULT 0.0,
        dc_board_wh REAL DEFAULT 0.0,
        silicon_wh REAL DEFAULT 0.0,
        cpu_wh REAL DEFAULT 0.0,
        dgpu_wh REAL DEFAULT 0.0,
        active_seconds REAL DEFAULT 0.0,
        peak_wall_watts REAL DEFAULT 0.0,
        samples_count INTEGER DEFAULT 0,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS telemetry_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        wifi_ssid TEXT,
        wifi_rx_link_mbps REAL DEFAULT 0.0,
        wifi_tx_link_mbps REAL DEFAULT 0.0,
        wifi_live_rx_mbps REAL DEFAULT 0.0,
        wifi_live_tx_mbps REAL DEFAULT 0.0,
        wall_ac_watts REAL DEFAULT 0.0,
        dc_board_watts REAL DEFAULT 0.0,
        silicon_watts REAL DEFAULT 0.0,
        cpu_watts REAL DEFAULT 0.0,
        dgpu_watts REAL DEFAULT 0.0,
        battery_pct REAL,
        battery_health_pct REAL,
        ac_online INTEGER DEFAULT 1,
        cpu_utility_pct REAL DEFAULT 0.0,
        cpu_turbo_ghz REAL DEFAULT 0.0,
        ram_used_gib REAL DEFAULT 0.0,
        ram_usage_pct REAL DEFAULT 0.0,
        commit_used_gib REAL DEFAULT 0.0,
        swap_spill_gib REAL DEFAULT 0.0,
        dgpu_util_pct REAL DEFAULT 0.0,
        dgpu_vram_mib REAL DEFAULT 0.0,
        dgpu_temp_c REAL DEFAULT 0.0,
        igpu_util_pct REAL DEFAULT 0.0,
        igpu_shared_mib REAL DEFAULT 0.0,
        disk_used_pct REAL DEFAULT 0.0,
        disk_read_mbs REAL DEFAULT 0.0,
        disk_write_mbs REAL DEFAULT 0.0
    );
    CREATE INDEX IF NOT EXISTS idx_telemetry_logs_ts ON telemetry_logs(timestamp);

    CREATE TABLE IF NOT EXISTS wifi_speed_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        ssid TEXT,
        adapter TEXT,
        ipv4 TEXT,
        rx_link_mbps REAL DEFAULT 0.0,
        tx_link_mbps REAL DEFAULT 0.0,
        download_wire_mbps REAL DEFAULT 0.0,
        download_goodput_mbps REAL DEFAULT 0.0,
        download_peak_mbps REAL DEFAULT 0.0,
        upload_wire_mbps REAL DEFAULT 0.0,
        upload_goodput_mbps REAL DEFAULT 0.0,
        upload_peak_mbps REAL DEFAULT 0.0,
        ping_min_ms REAL,
        ping_avg_ms REAL,
        jitter_ms REAL,
        edge_colo TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_wifi_speed_logs_ts ON wifi_speed_logs(timestamp);

    -- Personal OS v1.0 tables (additive; SQLite stays the single source of truth).
    -- repo_path is stored normalized (resolved, lowercased, forward slashes) so
    -- grouping matches Rafiq World without creating duplicate project records.
    CREATE TABLE IF NOT EXISTS pos_projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slug TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'incubation',   -- 'active' | 'maintenance' | 'incubation' | 'archived'
        lane TEXT DEFAULT '',                       -- 'primary' | 'secondary' | 'protected' | ''
        project_type TEXT DEFAULT 'default',        -- 'startup' | 'client' | 'side' | 'research' | 'portfolio' | 'default'
        objective TEXT DEFAULT '',
        current_milestone TEXT DEFAULT '',
        repo_path TEXT DEFAULT '',
        parked_until TEXT DEFAULT '',               -- 'YYYY-MM-DD' wake-up date when parked
        park_reason TEXT DEFAULT '',                -- why parked / condition that unlocks it
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS pos_ideas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        problem TEXT DEFAULT '',
        estimated_value INTEGER DEFAULT 3,          -- 1 to 5
        suggested_project TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'inbox',       -- 'inbox' | 'promoted' | 'deferred' | 'dropped'
        parked_until TEXT DEFAULT '',               -- 'YYYY-MM-DD' wake-up date when deferred/parked
        park_reason TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        reviewed_at TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS pos_context_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_slug TEXT NOT NULL,
        what_i_was_doing TEXT DEFAULT '',
        what_changed TEXT DEFAULT '',
        current_state TEXT DEFAULT '',
        blocker TEXT DEFAULT '',
        next_action TEXT DEFAULT '',
        relevant_files TEXT DEFAULT '',
        resume_cost TEXT DEFAULT 'low',             -- 'low' | 'medium' | 'high'
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS pos_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_slug TEXT NOT NULL,
        objective TEXT DEFAULT '',
        planned_minutes INTEGER DEFAULT 90,
        actual_minutes INTEGER DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',      -- 'active' | 'completed' | 'aborted'
        handoff_id INTEGER,
        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        ended_at TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS pos_outputs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_slug TEXT NOT NULL,
        session_id INTEGER,
        activity TEXT DEFAULT '',
        output TEXT DEFAULT '',
        outcome TEXT DEFAULT '',
        impact TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS pos_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        week_start TEXT NOT NULL,                   -- 'YYYY-MM-DD'
        summary_md TEXT DEFAULT '',
        decisions_md TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # Additive priority columns on todo_items so existing DBs migrate in place
    # without losing open tasks or carry counts.
    cur.execute("PRAGMA table_info(todo_items)")
    todo_cols = {row[1] for row in cur.fetchall()}
    for col_name, col_def in (
        ("impact", "INTEGER DEFAULT 3"),
        ("alignment", "INTEGER DEFAULT 3"),
        ("urgency", "INTEGER DEFAULT 3"),
        ("effort", "INTEGER DEFAULT 3"),
        ("blocker", "TEXT DEFAULT ''"),
    ):
        if col_name not in todo_cols:
            cur.execute(f"ALTER TABLE todo_items ADD COLUMN {col_name} {col_def}")

    # Notes written before the rename carry source='baymax'. Nothing filters
    # on that value, so this is not a correctness fix - it keeps the column
    # honest for anyone reading the brain directly. The old default survives
    # in the schema of a database created before this change (SQLite cannot
    # alter a column default in place), which is inert because every insert
    # passes source explicitly instead of relying on the default.
    cur.execute("UPDATE developer_notes SET source = 'rafiq' WHERE source = 'baymax'")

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


# --- Todo list -------------------------------------------------------------
#
# Kept in SQLite like every other piece of local state, rather than a JSON file
# or the markdown mirror: the UI and the session-link poller touch this from two
# threads, and a file-as-database loses writes on a collision. The markdown copy
# under companion/data/notes/ exists only so the knowledge hub can index it.

VALID_RECURRENCES = ("", "daily", "weekdays", "weekly")


def _todo_row(row):
    """Turns a todo_items row into a plain dict (sqlite3.Row is not serialisable)."""
    keys = row.keys()
    return {
        "id": row["id"],
        "title": row["title"],
        "project": row["project"] or "",
        "status": row["status"],
        "is_must_win": bool(row["is_must_win"]),
        "recurrence": row["recurrence"] or "",
        "carry_count": row["carry_count"] or 0,
        "due_date": row["due_date"] or "",
        "impact": int(row["impact"]) if "impact" in keys and row["impact"] is not None else 3,
        "alignment": int(row["alignment"]) if "alignment" in keys and row["alignment"] is not None else 3,
        "urgency": int(row["urgency"]) if "urgency" in keys and row["urgency"] is not None else 3,
        "effort": int(row["effort"]) if "effort" in keys and row["effort"] is not None else 3,
        "blocker": (row["blocker"] or "") if "blocker" in keys else "",
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
    }


def add_todo(
    title,
    project="",
    recurrence="",
    due_date=None,
    impact=3,
    alignment=3,
    urgency=3,
    effort=3,
    blocker="",
    db_path=None,
):
    """Adds an open todo item and returns its new id."""
    init_db(db_path)
    if recurrence not in VALID_RECURRENCES:
        recurrence = ""
    if not due_date:
        due_date = datetime.now().strftime("%Y-%m-%d")
    impact = max(1, min(5, int(impact)))
    alignment = max(1, min(5, int(alignment)))
    urgency = max(1, min(5, int(urgency)))
    effort = max(1, min(5, int(effort)))
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO todo_items
           (title, project, recurrence, due_date, impact, alignment, urgency, effort, blocker)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            title.strip(),
            (project or "").strip(),
            recurrence,
            due_date,
            impact,
            alignment,
            urgency,
            effort,
            (blocker or "").strip(),
        ),
    )
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return new_id


def set_todo_priority(todo_id, impact=None, alignment=None, urgency=None, effort=None, blocker=None, db_path=None):
    """Updates priority scoring fields on a single todo item. Returns True if updated."""
    init_db(db_path)
    updates = []
    params = []
    for name, val in (
        ("impact", impact),
        ("alignment", alignment),
        ("urgency", urgency),
        ("effort", effort),
    ):
        if val is not None:
            updates.append(f"{name} = ?")
            params.append(max(1, min(5, int(val))))
    if blocker is not None:
        updates.append("blocker = ?")
        params.append(str(blocker).strip())
    if not updates:
        return False
    params.append(todo_id)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(f"UPDATE todo_items SET {', '.join(updates)} WHERE id = ?", params)
    changed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return changed


def get_todos(status="open", date_str=None, db_path=None):
    """Returns todo items, newest must-win first then oldest first.

    date_str=None returns every item of that status (all days); passing a date
    narrows to items due that day. Ordering is done in Python because the
    must-win pin is a boolean sort SQLite would need a CASE for."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if date_str:
        cur.execute(
            "SELECT * FROM todo_items WHERE status = ? AND due_date = ?",
            (status, date_str),
        )
    else:
        cur.execute("SELECT * FROM todo_items WHERE status = ?", (status,))
    rows = [_todo_row(r) for r in cur.fetchall()]
    conn.close()
    rows.sort(key=lambda t: (not t["is_must_win"], t["created_at"] or "", t["id"]))
    return rows


def complete_todo(todo_id, db_path=None):
    """Marks an item done. Recurring items spawn a fresh open copy for their next
    occurrence instead of staying done, so a daily chore never has to be re-typed."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT * FROM todo_items WHERE id = ?", (todo_id,))
    row = cur.fetchone()
    if row is None:
        conn.close()
        return False
    now = datetime.now()
    cur.execute(
        "UPDATE todo_items SET status = 'done', completed_at = ?, is_must_win = 0 WHERE id = ?",
        (now.isoformat(), todo_id),
    )
    recurrence = row["recurrence"] or ""
    if recurrence:
        cur.execute(
            "INSERT INTO todo_items (title, project, recurrence, due_date) VALUES (?, ?, ?, ?)",
            (row["title"], row["project"], recurrence, _next_occurrence(now, recurrence)),
        )
    conn.commit()
    conn.close()
    return True


def drop_todo(todo_id, db_path=None):
    """Marks an item dropped. Returns True if a row was updated."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "UPDATE todo_items SET status = 'dropped', is_must_win = 0 WHERE id = ?",
        (todo_id,),
    )
    changed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return changed


def set_must_win(todo_id, db_path=None):
    """Stars one item as the day's must-win, clearing any previous star so there
    is never more than one. Passing a falsy id just clears the current star."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("UPDATE todo_items SET is_must_win = 0 WHERE is_must_win = 1")
    if todo_id:
        cur.execute(
            "UPDATE todo_items SET is_must_win = 1 WHERE id = ? AND status = 'open'",
            (todo_id,),
        )
    conn.commit()
    conn.close()
    return True


def _next_occurrence(now, recurrence):
    """Returns the next 'YYYY-MM-DD' a recurring item falls due, counting from
    tomorrow so finishing it today does not immediately re-list it."""
    step = now + timedelta(days=1)
    if recurrence == "daily":
        return step.strftime("%Y-%m-%d")
    if recurrence == "weekdays":
        while step.weekday() >= 5:      # skip Saturday/Sunday
            step += timedelta(days=1)
        return step.strftime("%Y-%m-%d")
    if recurrence == "weekly":
        return (now + timedelta(days=7)).strftime("%Y-%m-%d")
    return step.strftime("%Y-%m-%d")


def carry_over_open_items(today=None, db_path=None):
    """Rolls every still-open item from an earlier day onto today, bumping its
    carry_count so the UI can show how many times it has been put off.

    Guarded by last_carried_date so calling it repeatedly in a day (the poller
    does) does not inflate the count. Returns the number of items carried."""
    init_db(db_path)
    if not today:
        today = datetime.now().strftime("%Y-%m-%d")
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, carry_count FROM todo_items "
        "WHERE status = 'open' AND due_date != ? AND (last_carried_date IS NULL OR last_carried_date != ?)",
        (today, today),
    )
    rows = cur.fetchall()
    for row in rows:
        cur.execute(
            "UPDATE todo_items SET due_date = ?, carry_count = ?, last_carried_date = ? WHERE id = ?",
            (today, (row["carry_count"] or 0) + 1, today, row["id"]),
        )
    conn.commit()
    conn.close()
    return len(rows)


def todos_for_project(project, db_path=None):
    """Open todos whose project matches, for the session-link feature. Case is
    ignored because session project names and typed names rarely agree exactly."""
    init_db(db_path)
    if not project:
        return []
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM todo_items WHERE status = 'open' AND LOWER(project) = LOWER(?)",
        (project.strip(),),
    )
    rows = [_todo_row(r) for r in cur.fetchall()]
    conn.close()
    return rows


def todo_day_summary(date_str=None, db_path=None):
    """Counts for the end-of-day recap: finished today, still open, carried."""
    init_db(db_path)
    if not date_str:
        date_str = datetime.now().strftime("%Y-%m-%d")
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) AS n FROM todo_items WHERE status = 'done' AND DATE(completed_at) = ?",
        (date_str,),
    )
    done_today = cur.fetchone()["n"]
    cur.execute(
        "SELECT COUNT(*) AS n FROM todo_items WHERE status = 'open' AND due_date = ?",
        (date_str,),
    )
    open_today = cur.fetchone()["n"]
    cur.execute(
        "SELECT COUNT(*) AS n FROM todo_items WHERE status = 'open' AND due_date = ? AND carry_count > 0",
        (date_str,),
    )
    carried = cur.fetchone()["n"]
    conn.close()
    return {"done_today": done_today, "open_today": open_today, "carried": carried}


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


def save_work_journal(notes: str, title: str = "", duration_minutes: int = 45, db_path=None) -> int:
    """Saves a post-sprint reflection journal entry."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO work_journals (title, notes, duration_minutes) VALUES (?, ?, ?)",
        (title, notes, duration_minutes),
    )
    journal_id = cur.lastrowid
    conn.commit()
    conn.close()
    return journal_id


def get_work_journals(limit: int = 50, db_path=None) -> list:
    """Returns past sprint journal entries, most recent first."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, timestamp, duration_minutes, title, notes FROM work_journals ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def save_architecture_idea(
    title: str,
    concept: str,
    implementation_plan: str = "",
    source_file: str = "",
    status: str = "idea",
    db_path=None,
) -> int:
    """Saves or updates an architectural concept with an actionable implementation plan."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO architecture_ideas (title, concept, implementation_plan, source_file, status, updated_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (title.strip(), concept.strip(), implementation_plan.strip(), source_file.strip(), status.strip()),
    )
    idea_id = cur.lastrowid
    conn.commit()
    conn.close()
    return idea_id


def get_architecture_ideas(status: str = None, db_path=None) -> list:
    """Returns architecture ideas, optionally filtered by status ('idea', 'in_progress', 'implemented')."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if status:
        cur.execute(
            "SELECT id, title, concept, implementation_plan, source_file, status, created_at, updated_at FROM architecture_ideas WHERE status = ? ORDER BY updated_at DESC",
            (status,),
        )
    else:
        cur.execute(
            "SELECT id, title, concept, implementation_plan, source_file, status, created_at, updated_at FROM architecture_ideas ORDER BY updated_at DESC"
        )
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_architecture_idea_status(idea_id: int, status: str, db_path=None) -> bool:
    """Updates the lifecycle status of an architecture idea."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        "UPDATE architecture_ideas SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (status, idea_id),
    )
    updated = cur.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def delete_architecture_idea(idea_id: int, db_path=None) -> bool:
    """Deletes an architecture idea by id."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("DELETE FROM architecture_ideas WHERE id = ?", (idea_id,))
    removed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return removed


def save_code_snippet(
    title: str,
    language: str,
    code: str,
    explanation: str = "",
    tags: str = "",
    db_path=None,
) -> int:
    """Saves a developer code snippet with notes and tags."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO code_snippets (title, language, code, explanation, tags)
        VALUES (?, ?, ?, ?, ?)
        """,
        (title.strip(), language.strip(), code.strip(), explanation.strip(), tags.strip()),
    )
    snippet_id = cur.lastrowid
    conn.commit()
    conn.close()
    return snippet_id


def get_code_snippets(tag: str = None, db_path=None) -> list:
    """Returns saved code snippets, most recent first."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if tag:
        cur.execute(
            "SELECT id, title, language, code, explanation, tags, created_at FROM code_snippets WHERE tags LIKE ? ORDER BY id DESC",
            (f"%{tag}%",),
        )
    else:
        cur.execute(
            "SELECT id, title, language, code, explanation, tags, created_at FROM code_snippets ORDER BY id DESC"
        )
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_code_snippet(snippet_id: int, db_path=None) -> bool:
    """Deletes a code snippet by id."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("DELETE FROM code_snippets WHERE id = ?", (snippet_id,))
    removed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return removed


def save_developer_note(title, content, tags="", source="rafiq", db_path=None):
    """Persists a study or coding note in developer_profile.db so Rafiq can retrieve it when clearing doubts."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO developer_notes (title, content, tags, source, updated_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (str(title).strip() or "Untitled Note", str(content).strip(), str(tags).strip(), str(source).strip() or "rafiq"),
    )
    note_id = cur.lastrowid
    conn.commit()
    conn.close()
    return note_id


def get_developer_notes(tag=None, limit=100, db_path=None):
    """Returns saved developer notes ordered most recent first."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if tag:
        cur.execute(
            "SELECT id, title, content, tags, source, created_at, updated_at FROM developer_notes WHERE tags LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{tag}%", limit),
        )
    else:
        cur.execute(
            "SELECT id, title, content, tags, source, created_at, updated_at FROM developer_notes ORDER BY id DESC LIMIT ?",
            (limit,),
        )
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_developer_note(note_id, db_path=None):
    """Deletes a developer note by id."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("DELETE FROM developer_notes WHERE id = ?", (note_id,))
    removed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return removed


def record_electricity_delta(
    date_str,
    wall_ac_wh_delta,
    dc_board_wh_delta,
    silicon_wh_delta,
    cpu_wh_delta,
    dgpu_wh_delta,
    elapsed_seconds,
    current_wall_watts,
    samples_delta=1,
    seed_if_new=None,
    db_path=None,
):
    """Integrates a time-slice of measured electricity usage (Wh) into today's SQLite ledger.

    If `seed_if_new` is provided and today's row does not exist yet, initializes
    today's ledger with the hardware counter energy accumulated during today's
    boot session before adding subsequent live deltas.
    """
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()

    cur.execute(
        "SELECT wall_ac_wh, peak_wall_watts FROM electricity_daily_ledger WHERE date = ?",
        (date_str,),
    )
    existing = cur.fetchone()

    if existing is None and seed_if_new:
        cur.execute(
            """
            INSERT INTO electricity_daily_ledger (
                date, wall_ac_wh, dc_board_wh, silicon_wh, cpu_wh, dgpu_wh,
                active_seconds, peak_wall_watts, samples_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                date_str,
                max(0.0, float(seed_if_new.get("wall_ac_wh", 0.0))),
                max(0.0, float(seed_if_new.get("dc_board_wh", 0.0))),
                max(0.0, float(seed_if_new.get("silicon_wh", 0.0))),
                max(0.0, float(seed_if_new.get("cpu_wh", 0.0))),
                max(0.0, float(seed_if_new.get("dgpu_wh", 0.0))),
                max(0.0, float(seed_if_new.get("active_seconds", 0.0))),
                max(0.0, float(current_wall_watts)),
                max(1, int(samples_delta)),
            ),
        )
    elif existing is None:
        cur.execute(
            """
            INSERT INTO electricity_daily_ledger (
                date, wall_ac_wh, dc_board_wh, silicon_wh, cpu_wh, dgpu_wh,
                active_seconds, peak_wall_watts, samples_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                date_str,
                max(0.0, float(wall_ac_wh_delta)),
                max(0.0, float(dc_board_wh_delta)),
                max(0.0, float(silicon_wh_delta)),
                max(0.0, float(cpu_wh_delta)),
                max(0.0, float(dgpu_wh_delta)),
                max(0.0, float(elapsed_seconds)),
                max(0.0, float(current_wall_watts)),
                max(1, int(samples_delta)),
            ),
        )
    else:
        new_peak = max(float(existing["peak_wall_watts"] or 0.0), float(current_wall_watts))
        cur.execute(
            """
            UPDATE electricity_daily_ledger
            SET wall_ac_wh = wall_ac_wh + ?,
                dc_board_wh = dc_board_wh + ?,
                silicon_wh = silicon_wh + ?,
                cpu_wh = cpu_wh + ?,
                dgpu_wh = dgpu_wh + ?,
                active_seconds = active_seconds + ?,
                peak_wall_watts = ?,
                samples_count = samples_count + ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE date = ?
            """,
            (
                max(0.0, float(wall_ac_wh_delta)),
                max(0.0, float(dc_board_wh_delta)),
                max(0.0, float(silicon_wh_delta)),
                max(0.0, float(cpu_wh_delta)),
                max(0.0, float(dgpu_wh_delta)),
                max(0.0, float(elapsed_seconds)),
                new_peak,
                max(1, int(samples_delta)),
                date_str,
            ),
        )

    conn.commit()
    conn.close()


def get_electricity_ledger_summary(rate_inr=8.0, rate_usd=0.15, days=30, db_path=None):
    """Returns true integrated Wh/kWh, average watts, peak watts, and cost for Today & Last 30 Days."""
    prune_old_telemetry_logs(retention_days=days, db_path=db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()

    today_str = datetime.now().strftime("%Y-%m-%d")
    cur.execute(
        "SELECT * FROM electricity_daily_ledger WHERE date = ?",
        (today_str,),
    )
    today_row = cur.fetchone()

    cur.execute(
        "SELECT * FROM electricity_daily_ledger ORDER BY date DESC LIMIT ?",
        (int(days),),
    )
    history_rows = [dict(r) for r in cur.fetchall()]
    conn.close()

    if today_row:
        t_wall_wh = float(today_row["wall_ac_wh"] or 0.0)
        t_dc_wh = float(today_row["dc_board_wh"] or 0.0)
        t_sil_wh = float(today_row["silicon_wh"] or 0.0)
        t_cpu_wh = float(today_row["cpu_wh"] or 0.0)
        t_dgpu_wh = float(today_row["dgpu_wh"] or 0.0)
        t_sec = float(today_row["active_seconds"] or 0.0)
        t_peak_w = float(today_row["peak_wall_watts"] or 0.0)
        t_samples = int(today_row["samples_count"] or 0)
    else:
        t_wall_wh = t_dc_wh = t_sil_wh = t_cpu_wh = t_dgpu_wh = t_sec = t_peak_w = 0.0
        t_samples = 0

    t_hours = t_sec / 3600.0 if t_sec > 0 else 0.0
    t_avg_wall_w = (t_wall_wh / t_hours) if t_hours > 0.001 else 0.0
    t_avg_sil_w = (t_sil_wh / t_hours) if t_hours > 0.001 else 0.0
    t_wall_kwh = t_wall_wh / 1000.0

    m_wall_wh = sum(float(r.get("wall_ac_wh") or 0.0) for r in history_rows)
    m_sil_wh = sum(float(r.get("silicon_wh") or 0.0) for r in history_rows)
    m_sec = sum(float(r.get("active_seconds") or 0.0) for r in history_rows)
    m_peak_w = max([float(r.get("peak_wall_watts") or 0.0) for r in history_rows] or [0.0])
    m_hours = m_sec / 3600.0 if m_sec > 0 else 0.0
    m_avg_wall_w = (m_wall_wh / m_hours) if m_hours > 0.001 else t_avg_wall_w
    m_wall_kwh = m_wall_wh / 1000.0

    # Time-weighted 30-day projection using true integrated average watts (not a 1s spike!)
    proj_8h_month_kwh = (m_avg_wall_w * 8.0 * 30.0) / 1000.0

    return {
        "today_date": today_str,
        "today_wall_wh": round(t_wall_wh, 2),
        "today_wall_kwh": round(t_wall_kwh, 4),
        "today_dc_wh": round(t_dc_wh, 2),
        "today_silicon_wh": round(t_sil_wh, 2),
        "today_cpu_wh": round(t_cpu_wh, 2),
        "today_dgpu_wh": round(t_dgpu_wh, 2),
        "today_active_hours": round(t_hours, 2),
        "today_avg_wall_watts": round(t_avg_wall_w, 2),
        "today_avg_silicon_watts": round(t_avg_sil_w, 2),
        "today_peak_wall_watts": round(t_peak_w, 2),
        "today_cost_inr": round(t_wall_kwh * rate_inr, 2),
        "today_cost_usd": round(t_wall_kwh * rate_usd, 4),
        "today_samples": t_samples,
        "month_days_logged": len(history_rows),
        "month_wall_wh": round(m_wall_wh, 2),
        "month_wall_kwh": round(m_wall_kwh, 4),
        "month_silicon_wh": round(m_sil_wh, 2),
        "month_active_hours": round(m_hours, 2),
        "month_avg_wall_watts": round(m_avg_wall_w, 2),
        "month_peak_wall_watts": round(m_peak_w, 2),
        "month_cost_inr": round(m_wall_kwh * rate_inr, 2),
        "month_cost_usd": round(m_wall_kwh * rate_usd, 4),
        "time_weighted_monthly_8h_kwh": round(proj_8h_month_kwh, 2),
        "time_weighted_monthly_8h_cost_inr": round(proj_8h_month_kwh * rate_inr, 2),
        "time_weighted_monthly_8h_cost_usd": round(proj_8h_month_kwh * rate_usd, 2),
        "daily_history": history_rows[:14],
    }


def prune_old_telemetry_logs(
    retention_days=TELEMETRY_RETENTION_DAYS,
    now=None,
    db_path=None,
):
    """Deletes Wi-Fi speed, electricity ledger, and system telemetry logs older than `retention_days` (default 30 days)."""
    init_db(db_path)
    ref_now = now or datetime.now()
    cutoff_dt = ref_now - timedelta(days=int(retention_days))
    cutoff_ts = cutoff_dt.strftime("%Y-%m-%dT%H:%M:%S")
    cutoff_date = cutoff_dt.strftime("%Y-%m-%d")

    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("DELETE FROM telemetry_logs WHERE timestamp < ?", (cutoff_ts,))
    del_tel = cur.rowcount
    cur.execute("DELETE FROM wifi_speed_logs WHERE timestamp < ?", (cutoff_ts,))
    del_wifi = cur.rowcount
    cur.execute("DELETE FROM electricity_daily_ledger WHERE date < ?", (cutoff_date,))
    del_elec = cur.rowcount
    conn.commit()
    conn.close()
    return {
        "cutoff_timestamp": cutoff_ts,
        "cutoff_date": cutoff_date,
        "telemetry_deleted": max(0, del_tel),
        "wifi_speed_deleted": max(0, del_wifi),
        "electricity_daily_deleted": max(0, del_elec),
    }


def record_telemetry_snapshot(
    snapshot,
    timestamp=None,
    prune=True,
    retention_days=TELEMETRY_RETENTION_DAYS,
    db_path=None,
):
    """Logs a unified periodic snapshot of Wi-Fi, Electricity, Battery, CPU, RAM, GPUs & Disk into SQLite."""
    if not snapshot or not isinstance(snapshot, dict):
        return None
    init_db(db_path)

    ts = timestamp or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    cpu = snapshot.get("cpu") or {}
    ram = snapshot.get("ram") or {}
    gpus = snapshot.get("gpus") or []
    wifi = snapshot.get("wifi") or {}
    elec = snapshot.get("electricity") or {}
    sp = snapshot.get("storage_and_power") or {}

    ls = wifi.get("link_speed") or {}
    lt = wifi.get("live_traffic") or {}
    pw = elec.get("power_breakdown_watts") or {}
    bat = elec.get("battery_hardware") or {}

    dgpu = next(
        (g for g in gpus if g.get("nvidia_hardware") or "Dedicated" in g.get("type", "")),
        None,
    )
    igpu = next((g for g in gpus if g is not dgpu), None)
    nv = (dgpu.get("nvidia_hardware") or {}) if dgpu else {}

    drives = sp.get("drives") or []
    io = sp.get("io") or {}
    disk_used_pct = float(drives[0].get("usage_percent", 0.0)) if drives else 0.0

    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO telemetry_logs (
            timestamp,
            wifi_ssid, wifi_rx_link_mbps, wifi_tx_link_mbps, wifi_live_rx_mbps, wifi_live_tx_mbps,
            wall_ac_watts, dc_board_watts, silicon_watts, cpu_watts, dgpu_watts,
            battery_pct, battery_health_pct, ac_online,
            cpu_utility_pct, cpu_turbo_ghz,
            ram_used_gib, ram_usage_pct, commit_used_gib, swap_spill_gib,
            dgpu_util_pct, dgpu_vram_mib, dgpu_temp_c,
            igpu_util_pct, igpu_shared_mib,
            disk_used_pct, disk_read_mbs, disk_write_mbs
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ts,
            wifi.get("ssid") if wifi.get("connected") else None,
            float(ls.get("receive_mbps", 0.0)),
            float(ls.get("transmit_mbps", 0.0)),
            float(lt.get("rx_mbps", 0.0)),
            float(lt.get("tx_mbps", 0.0)),
            float(pw.get("estimated_wall_socket_ac_w", 0.0)),
            float(pw.get("total_dc_system_w", 0.0)),
            float(pw.get("measured_silicon_total_w", 0.0)),
            float(pw.get("cpu_package_total_w", 0.0)),
            float(pw.get("dgpu_nvidia_w", 0.0)),
            float(bat["charge_percent"]) if bat.get("charge_percent") is not None else None,
            float(bat["health_percent"]) if bat.get("health_percent") is not None else None,
            1 if bat.get("ac_online", True) else 0,
            float(cpu.get("utility_percent", 0.0)),
            float(cpu.get("effective_turbo_clock_ghz") or cpu.get("base_clock_ghz") or 0.0),
            float(ram.get("in_use_gib", 0.0)),
            float(ram.get("usage_percent", 0.0)),
            float(ram.get("commit_used_gib", 0.0)),
            float(ram.get("pagefile_spill_gib", 0.0)),
            float(nv.get("core_util_percent", dgpu.get("wddm_engine_peak_percent", 0.0) if dgpu else 0.0)),
            float(nv.get("vram_used_mib", dgpu.get("wddm_dedicated_used_mib", 0.0) if dgpu else 0.0)),
            float(nv.get("temperature_c", 0.0)),
            float(igpu.get("wddm_engine_peak_percent", 0.0)) if igpu else 0.0,
            float(igpu.get("wddm_shared_used_mib", 0.0)) if igpu else 0.0,
            disk_used_pct,
            float(io.get("read_mbs", 0.0)),
            float(io.get("write_mbs", 0.0)),
        ),
    )
    row_id = cur.lastrowid
    conn.commit()
    conn.close()

    if prune:
        prune_old_telemetry_logs(retention_days=retention_days, db_path=db_path)
    return row_id


def record_wifi_speed_log(
    wifi_result,
    timestamp=None,
    prune=True,
    retention_days=TELEMETRY_RETENTION_DAYS,
    db_path=None,
):
    """Records a completed Wi-Fi speed test (download/upload/latency/link) into `wifi_speed_logs` and prunes >30d rows."""
    if not wifi_result or not wifi_result.get("connected"):
        return None
    bw = wifi_result.get("internet_speed") or {}
    if not bw:
        return None
    init_db(db_path)

    ts = timestamp or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    ls = wifi_result.get("link_speed_under_load") or wifi_result.get("link_speed") or {}
    lat = wifi_result.get("latency") or {}

    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO wifi_speed_logs (
            timestamp, ssid, adapter, ipv4,
            rx_link_mbps, tx_link_mbps,
            download_wire_mbps, download_goodput_mbps, download_peak_mbps,
            upload_wire_mbps, upload_goodput_mbps, upload_peak_mbps,
            ping_min_ms, ping_avg_ms, jitter_ms, edge_colo
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ts,
            wifi_result.get("ssid"),
            wifi_result.get("adapter"),
            wifi_result.get("ipv4_address"),
            float(ls.get("receive_mbps", 0.0)),
            float(ls.get("transmit_mbps", 0.0)),
            float(bw.get("download_wire_mbps", 0.0)),
            float(bw.get("download_goodput_mbps", 0.0)),
            float(bw.get("download_peak_wire_mbps", 0.0)),
            float(bw.get("upload_wire_mbps", 0.0)),
            float(bw.get("upload_goodput_mbps", 0.0)),
            float(bw.get("upload_peak_wire_mbps", 0.0)),
            float(lat["min_ms"]) if lat.get("min_ms") is not None else None,
            float(lat["avg_ms"]) if lat.get("avg_ms") is not None else None,
            float(lat["jitter_ms"]) if lat.get("jitter_ms") is not None else None,
            lat.get("edge_colo"),
        ),
    )
    row_id = cur.lastrowid
    conn.commit()
    conn.close()

    if prune:
        prune_old_telemetry_logs(retention_days=retention_days, db_path=db_path)
    return row_id


def get_telemetry_logs(
    limit=60,
    speed_limit=25,
    retention_days=TELEMETRY_RETENTION_DAYS,
    db_path=None,
):
    """Prunes >30-day rows and returns recent telemetry logs, Wi-Fi speed test logs, daily electricity ledger, and 30d stats."""
    prune_old_telemetry_logs(retention_days=retention_days, db_path=db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM telemetry_logs ORDER BY timestamp DESC, id DESC LIMIT ?",
        (int(limit),),
    )
    telemetry_rows = [dict(r) for r in cur.fetchall()]

    cur.execute(
        "SELECT * FROM wifi_speed_logs ORDER BY timestamp DESC, id DESC LIMIT ?",
        (int(speed_limit),),
    )
    wifi_speed_rows = [dict(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT
            COUNT(*) AS total_snapshots,
            MIN(timestamp) AS oldest_snapshot,
            MAX(timestamp) AS newest_snapshot,
            ROUND(AVG(wall_ac_watts), 2) AS avg_wall_watts,
            ROUND(MAX(wall_ac_watts), 2) AS max_wall_watts,
            ROUND(AVG(cpu_utility_pct), 1) AS avg_cpu_pct,
            ROUND(AVG(ram_usage_pct), 1) AS avg_ram_pct,
            ROUND(MAX(ram_usage_pct), 1) AS max_ram_pct,
            ROUND(MAX(dgpu_temp_c), 1) AS max_dgpu_temp_c,
            ROUND(AVG(wifi_rx_link_mbps), 1) AS avg_wifi_link_mbps
        FROM telemetry_logs
        """
    )
    agg_tel = dict(cur.fetchone() or {})

    cur.execute(
        """
        SELECT
            COUNT(*) AS total_speed_tests,
            ROUND(AVG(download_wire_mbps), 2) AS avg_download_mbps,
            ROUND(MAX(download_peak_mbps), 2) AS max_download_mbps,
            ROUND(AVG(upload_wire_mbps), 2) AS avg_upload_mbps,
            ROUND(AVG(ping_min_ms), 2) AS avg_ping_ms
        FROM wifi_speed_logs
        """
    )
    agg_wifi = dict(cur.fetchone() or {})

    cur.execute(
        "SELECT * FROM electricity_daily_ledger ORDER BY date DESC LIMIT ?",
        (int(retention_days),),
    )
    daily_elec = [dict(r) for r in cur.fetchall()]
    conn.close()

    return {
        "retention_days": int(retention_days),
        "summary": {
            "total_snapshots": int(agg_tel.get("total_snapshots") or 0),
            "oldest_snapshot": agg_tel.get("oldest_snapshot"),
            "newest_snapshot": agg_tel.get("newest_snapshot"),
            "avg_wall_watts": agg_tel.get("avg_wall_watts") or 0.0,
            "max_wall_watts": agg_tel.get("max_wall_watts") or 0.0,
            "avg_cpu_pct": agg_tel.get("avg_cpu_pct") or 0.0,
            "avg_ram_pct": agg_tel.get("avg_ram_pct") or 0.0,
            "max_ram_pct": agg_tel.get("max_ram_pct") or 0.0,
            "max_dgpu_temp_c": agg_tel.get("max_dgpu_temp_c") or 0.0,
            "avg_wifi_link_mbps": agg_tel.get("avg_wifi_link_mbps") or 0.0,
            "total_speed_tests": int(agg_wifi.get("total_speed_tests") or 0),
            "avg_download_mbps": agg_wifi.get("avg_download_mbps") or 0.0,
            "max_download_mbps": agg_wifi.get("max_download_mbps") or 0.0,
            "avg_upload_mbps": agg_wifi.get("avg_upload_mbps") or 0.0,
            "avg_ping_ms": agg_wifi.get("avg_ping_ms") or 0.0,
            "electricity_days_logged": len(daily_elec),
        },
        "telemetry_logs": telemetry_rows,
        "wifi_speed_logs": wifi_speed_rows,
        "electricity_daily_ledger": daily_elec,
    }


# --- Personal OS v1.0 ------------------------------------------------------
#
# Stores the Project Firewall, Idea Admission Inbox (with parked_until dates),
# context snapshots, project sessions, outputs, and weekly reviews in the same
# SQLite database as todos and developer memory so there is only one source of
# truth and zero paid external services.


def upsert_pos_project(
    slug,
    name,
    state="incubation",
    lane="",
    project_type="default",
    objective="",
    current_milestone="",
    repo_path="",
    parked_until="",
    park_reason="",
    db_path=None,
):
    """Inserts or updates a Personal OS project record keyed by slug."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO pos_projects
           (slug, name, state, lane, project_type, objective, current_milestone,
            repo_path, parked_until, park_reason, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
           ON CONFLICT(slug) DO UPDATE SET
               name = excluded.name,
               state = excluded.state,
               lane = excluded.lane,
               project_type = excluded.project_type,
               objective = excluded.objective,
               current_milestone = excluded.current_milestone,
               repo_path = excluded.repo_path,
               parked_until = excluded.parked_until,
               park_reason = excluded.park_reason,
               updated_at = CURRENT_TIMESTAMP""",
        (
            slug,
            name.strip(),
            state,
            lane,
            project_type,
            objective,
            current_milestone,
            repo_path,
            parked_until,
            park_reason,
        ),
    )
    conn.commit()
    cur.execute("SELECT * FROM pos_projects WHERE slug = ?", (slug,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def get_pos_project(slug, db_path=None):
    """Returns a single project dict by slug, or None."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT * FROM pos_projects WHERE slug = ?", (slug,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def list_pos_projects(state=None, db_path=None):
    """Lists Personal OS projects, optionally filtered by firewall state."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if state:
        cur.execute(
            "SELECT * FROM pos_projects WHERE state = ? ORDER BY name COLLATE NOCASE",
            (state,),
        )
    else:
        cur.execute("SELECT * FROM pos_projects ORDER BY state, name COLLATE NOCASE")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def update_pos_project_state(slug, state, parked_until="", park_reason="", db_path=None):
    """Updates a project's firewall state and parking metadata. Returns updated row or None."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """UPDATE pos_projects
           SET state = ?, parked_until = ?, park_reason = ?, updated_at = CURRENT_TIMESTAMP
           WHERE slug = ?""",
        (state, parked_until, park_reason, slug),
    )
    if cur.rowcount == 0:
        conn.close()
        return None
    conn.commit()
    cur.execute("SELECT * FROM pos_projects WHERE slug = ?", (slug,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def add_pos_idea(
    title,
    problem="",
    estimated_value=3,
    suggested_project="",
    status="inbox",
    parked_until="",
    park_reason="",
    db_path=None,
):
    """Captures a new uncommitted idea into the admission inbox."""
    init_db(db_path)
    value = max(1, min(5, int(estimated_value)))
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO pos_ideas
           (title, problem, estimated_value, suggested_project, status, parked_until, park_reason)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            title.strip(),
            (problem or "").strip(),
            value,
            (suggested_project or "").strip(),
            status,
            (parked_until or "").strip(),
            (park_reason or "").strip(),
        ),
    )
    new_id = cur.lastrowid
    conn.commit()
    cur.execute("SELECT * FROM pos_ideas WHERE id = ?", (new_id,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def list_pos_ideas(status=None, db_path=None):
    """Lists ideas, optionally filtered by status ('inbox' | 'promoted' | 'deferred' | 'dropped')."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if status:
        cur.execute(
            "SELECT * FROM pos_ideas WHERE status = ? ORDER BY estimated_value DESC, id DESC",
            (status,),
        )
    else:
        cur.execute("SELECT * FROM pos_ideas ORDER BY status, estimated_value DESC, id DESC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def update_pos_idea(idea_id, status, parked_until="", park_reason="", db_path=None):
    """Reviews/updates an idea's admission status and optional parking date."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """UPDATE pos_ideas
           SET status = ?, parked_until = ?, park_reason = ?, reviewed_at = CURRENT_TIMESTAMP
           WHERE id = ?""",
        (status, (parked_until or "").strip(), (park_reason or "").strip(), idea_id),
    )
    if cur.rowcount == 0:
        conn.close()
        return None
    conn.commit()
    cur.execute("SELECT * FROM pos_ideas WHERE id = ?", (idea_id,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def add_pos_snapshot(
    project_slug,
    what_i_was_doing="",
    what_changed="",
    current_state="",
    blocker="",
    next_action="",
    relevant_files="",
    resume_cost="low",
    db_path=None,
):
    """Saves a resumable context snapshot / handoff for a project."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO pos_context_snapshots
           (project_slug, what_i_was_doing, what_changed, current_state,
            blocker, next_action, relevant_files, resume_cost)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            project_slug,
            what_i_was_doing,
            what_changed,
            current_state,
            blocker,
            next_action,
            relevant_files,
            resume_cost,
        ),
    )
    new_id = cur.lastrowid
    conn.commit()
    cur.execute("SELECT * FROM pos_context_snapshots WHERE id = ?", (new_id,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def get_latest_pos_snapshot(project_slug, db_path=None):
    """Returns the most recent context snapshot for a project, or None."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """SELECT * FROM pos_context_snapshots
           WHERE project_slug = ? ORDER BY id DESC LIMIT 1""",
        (project_slug,),
    )
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def add_pos_output(
    project_slug,
    activity="",
    output="",
    outcome="",
    impact="",
    session_id=None,
    db_path=None,
):
    """Logs a four-level Output Engine entry (Activity -> Output -> Outcome -> Impact)."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO pos_outputs
           (project_slug, session_id, activity, output, outcome, impact)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (project_slug, session_id, activity, output, outcome, impact),
    )
    new_id = cur.lastrowid
    conn.commit()
    cur.execute("SELECT * FROM pos_outputs WHERE id = ?", (new_id,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def list_pos_outputs(project_slug=None, limit=50, db_path=None):
    """Lists recent Output Engine entries, newest first."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    if project_slug:
        cur.execute(
            "SELECT * FROM pos_outputs WHERE project_slug = ? ORDER BY id DESC LIMIT ?",
            (project_slug, int(limit)),
        )
    else:
        cur.execute("SELECT * FROM pos_outputs ORDER BY id DESC LIMIT ?", (int(limit),))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def add_pos_review(week_start, summary_md="", decisions_md="", db_path=None):
    """Saves a weekly Sunday review record."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO pos_reviews (week_start, summary_md, decisions_md)
           VALUES (?, ?, ?)""",
        (week_start, summary_md or "", decisions_md or ""),
    )
    new_id = cur.lastrowid
    conn.commit()
    cur.execute("SELECT * FROM pos_reviews WHERE id = ?", (new_id,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def list_pos_reviews(limit=12, db_path=None):
    """Lists saved weekly Sunday reviews, newest first."""
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT * FROM pos_reviews ORDER BY id DESC LIMIT ?", (int(limit),))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows
