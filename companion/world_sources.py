"""Gathers what Rafiq World shows, and remembers where each building stands
and which stage of it the user has seen.

Every source is read on its own and falls back to "nothing" or its last good
answer: a locked database or half-written file may blank one detail, never the
world. Nothing here writes to a project, the harness or a host's own data; the
only files written are world_state.json (building slots) and world_seen.json
(seen stages).
"""

import csv
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time

import opencode_sessions
import permission_delivery
import recent_projects
import status_store
from companion import personal_os, project_location, world_model

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / "data"
CONFIG_PATH = DATA_DIR / "world.json"
STATE_PATH = DATA_DIR / "world_state.json"
STATE_VERSION = 1
# Apart from the slots, so a problem with one can't cost the other.
SEEN_PATH = DATA_DIR / "world_seen.json"
SEEN_VERSION = 1
# "All" in practice; discover_recent_projects defaults to 5.
RECENT_LIMIT = 500
# Folders rarely change repo, but one can become a repo while we run.
ROOT_CACHE_SECONDS = 300.0

_lock = threading.RLock()
_root_cache = {}       # raw path -> (checked_at, root or None)
_history_cache = {}    # path -> ((mtime, size, day), totals)
_slots = None
_seen = None           # project id -> stage, None until the file could be read


def reset_caches():
    """Forgets everything held in memory (tests, and a config reload)."""
    global _slots, _seen
    with _lock:
        _root_cache.clear()
        _history_cache.clear()
        _slots = None
        _seen = None


def _safely(label, read, fallback):
    try:
        return read()
    except Exception:
        logger.debug("World source failed: %s", label, exc_info=True)
        return fallback


# --- Config ------------------------------------------------------------------

def load_config(path=None):
    """Reads world.json, dropping anything invalid instead of failing: it is
    edited by hand, and one typo should not take the world down."""
    try:
        raw = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    projects = {}
    entries = raw.get("projects")
    for key, value in (entries if isinstance(entries, dict) else {}).items():
        if not isinstance(value, dict):
            continue
        clean = {}
        if value.get("type") in personal_os.VALID_PROJECT_TYPES:
            clean["type"] = value["type"]
        stage = value.get("stage")
        # bool is an int in Python, so `"stage": true` would read as stage 1.
        if type(stage) is int and stage in personal_os.HARNESS_STAGE_SLUGS:
            clean["stage"] = stage
        name = value.get("displayName")
        if isinstance(name, str) and name.strip():
            clean["displayName"] = name.strip()
        projects[personal_os.normalize_repo_path(key)] = clean

    hidden = raw.get("hideProjects")
    return {
        "projects": projects,
        "hidden": frozenset(
            personal_os.normalize_repo_path(p)
            for p in (hidden if isinstance(hidden, list) else [])
            if isinstance(p, str) and p.strip()
        ),
    }


# --- Projects ----------------------------------------------------------------

def _is_project_folder(root):
    """False for places sessions merely get started in. Without this the home
    folder and agents' scratch folders each got a building; sessions there
    still show, under Unsorted."""
    temp = Path(tempfile.gettempdir()).resolve()
    return root not in (Path.home().resolve(), Path(root.anchor)) and not root.is_relative_to(temp)


def _find_root(path):
    root = project_location.project_root(path)
    return root if root is not None and _is_project_folder(root) else None


def _root_of(path):
    raw = str(path or "").strip()
    if not raw:
        return None
    now = time.monotonic()
    cached = _root_cache.get(raw)
    if cached is not None and now - cached[0] < ROOT_CACHE_SECONDS:
        return cached[1]
    root = _safely("project root", lambda: _find_root(raw), None)
    _root_cache[raw] = (now, root)
    return root


def _project_id(root):
    return str(root).replace("\\", "/").rstrip("/").lower()


def _add_project(projects, root, last_used=0.0, name="", pos_type=""):
    project_id = _project_id(root)
    known = projects.get(project_id)
    if known is None:
        folder = root.name or str(root)
        known = projects[project_id] = {
            "id": project_id, "name": folder, "folder": folder, "root": root,
            "last_used": 0.0, "pos_type": "", "harness_type": "",
        }
    known["last_used"] = max(known["last_used"], float(last_used or 0.0))
    if name:
        known["name"] = name
    if pos_type:
        known["pos_type"] = pos_type


def _harness_type(root):
    """An optional `projectType` in the harness marker. The harness does not
    write one today; reading it means nothing changes here if it starts to."""
    try:
        marker = json.loads(
            (root / project_location.HARNESS_MARKER).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return ""
    value = marker.get("projectType") if isinstance(marker, dict) else ""
    return value if isinstance(value, str) else ""


def _collect_projects(sessions, recent, pos_rows, opencode_rows):
    projects = {}
    for item in recent:
        root = _root_of(item["path"])
        if root is not None:
            _add_project(projects, root, item.get("modified_at"))
    for row in opencode_rows:
        root = _root_of(row["directory"])
        # Rows outlive the folders they ran in.
        if root is not None and root.is_dir():
            _add_project(projects, root, row["updated_at"])
    for row in pos_rows:
        root = _root_of(row.get("repo_path"))
        if root is not None and root.is_dir():
            _add_project(
                projects, root, name=row.get("name") or "", pos_type=row.get("project_type") or ""
            )
    for session in sessions:
        root = _root_of(session.cwd)
        if root is not None:
            _add_project(projects, root, session.updated_at)
    return projects


# --- Sessions and tokens -----------------------------------------------------

def _session_row(session):
    root = _root_of(session.cwd)
    return {
        "id": session.session_id,
        "project_id": _project_id(root) if root is not None else "",
        "host": session.tool or "claude",
        "model": status_store.short_model_label(str(session.model)) if session.model else "",
        "status": session.display_status,
        "current_tool": str(session.current_tool or ""),
        "tokens": session.tokens_in + session.tokens_out,
        "context_window": session.context_window,
        "started_at": float(session.started_at),
        "updated_at": float(session.updated_at),
        "can_approve": permission_delivery.is_remotely_answerable(session),
        # OpenCode rows have no terminal to bring forward.
        "can_focus": bool(session.shell_pid),
    }


def _to_int(value):
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _local_day(stamp):
    try:
        return datetime.fromisoformat(stamp).astimezone().date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def history_totals(path=None, today=None):
    """Lifetime and today's tokens per lowercased folder name.

    history.csv is appended to on every finished turn and runs to tens of
    thousands of lines, so the result is kept until the file or day changes."""
    path = Path(path or status_store.HISTORY_CSV_PATH)
    today = today or datetime.now().date()
    known = _history_cache.get(path)
    try:
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size, today)
        if known and known[0] == key:
            return known[1]
        totals = _read_history(path, today)
    except FileNotFoundError:
        return {}
    except OSError:
        # Open in Excel, say. Crates must not vanish until it is closed.
        return known[1] if known else {}
    _history_cache[path] = (key, totals)
    return totals


def _read_history(path, today):
    totals = {}
    with open(path, newline="", encoding="utf-8", errors="replace") as handle:
        for row in csv.DictReader(handle):
            tokens = _to_int(row.get("tokens_in")) + _to_int(row.get("tokens_out"))
            if not tokens:
                continue
            entry = totals.setdefault(
                (row.get("project") or "").lower(), {"lifetime": 0, "today": 0}
            )
            entry["lifetime"] += tokens
            if _local_day(row.get("timestamp")) == today:
                entry["today"] += tokens
    return totals


def _opencode_totals(rows):
    totals = {}
    for row in rows:
        root = _root_of(row["directory"])
        if root is not None:
            project_id = _project_id(root)
            known = totals.setdefault(project_id, {"lifetime": 0, "today": 0})
            known["lifetime"] += row["tokens"]
            known["today"] += row.get("today", 0)
    return totals


# --- Slots -------------------------------------------------------------------

def _load_slots(path):
    """Saved slots, or None when the file is there but cannot be read now."""
    try:
        text = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        logger.debug("Slot file is locked: %s", path, exc_info=True)
        return None
    try:
        slots = json.loads(text)["slots"]
        clean = {k: v for k, v in slots.items() if type(v) is int and v >= 0}
        if len(set(clean.values())) != len(slots):
            raise ValueError("invalid or duplicate slots")
        return clean
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    # Keep the evidence: overwriting it would silently rearrange the world.
    backup = path.with_name(f"{path.stem}.corrupt-{int(time.time())}.json")
    logger.warning("Unreadable %s; keeping it as %s", path.name, backup.name)
    try:
        os.replace(path, backup)
    except OSError:
        return None
    return {}


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _save_slots(path, slots):
    _write_json(path, {"version": STATE_VERSION, "slots": slots})


def _remember_projects(projects):
    """Adds every project that already has a slot and still exists on disk.

    Transcripts expire, OpenCode's database gets locked, and Antigravity keeps
    no list at all. Without this a building would come and go with them.
    Caller holds _lock."""
    global _slots
    if _slots is None:
        _slots = _load_slots(Path(STATE_PATH))
    for project_id in _slots or {}:
        if project_id in projects:
            continue
        root = _root_of(project_id)
        # A folder that has since joined another repo is that project now.
        if root is not None and root.is_dir() and _project_id(root) == project_id:
            _add_project(projects, root)


def _update_slots(ordered_ids):
    """Caller holds _lock: FastAPI runs polls on several threads, and two
    interleaved load-assign-save rounds could give one slot to two projects.

    Gaps are never closed automatically. A missing project cannot be told from
    a source that failed quietly, and guessing wrong moves the user's buildings
    for good."""
    global _slots
    if _slots is None:
        # The file is locked. Placed for this poll only and never saved, so the
        # real positions come back as soon as it can be read.
        return world_model.assign_slots({}, ordered_ids)
    slots = world_model.assign_slots(_slots, ordered_ids)
    if slots != _slots:
        # Used even if saving fails: this run stays stable either way.
        _slots = slots
        _safely("slot save", lambda: _save_slots(Path(STATE_PATH), slots), None)
    return slots


# --- Seen stages -------------------------------------------------------------

def _load_seen(path):
    """Seen stages, or None when the file is there but cannot be read now."""
    try:
        text = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        logger.debug("Seen-stage file is locked: %s", path, exc_info=True)
        return None
    try:
        stages = json.loads(text)["stages"]
        return {
            k: v for k, v in stages.items()
            if type(v) is int and v in personal_os.HARNESS_STAGE_SLUGS
        }
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        # Not kept as evidence like the slots: losing it costs a celebration.
        logger.warning("Unreadable %s; starting over", path.name)
        return {}


def _seen_stages():
    """Caller holds _lock."""
    global _seen
    if _seen is None:
        _seen = _safely("seen stages", lambda: _load_seen(Path(SEEN_PATH)), None)
    return _seen


def record_seen_stages(stages):
    """Remembers the stage the user was shown for each project id. Ids the
    World doesn't show now are ignored. Returns False if it wasn't saved."""
    global _seen
    with _lock:
        shown, _, _ = _read_shown(load_config())
        known_ids = {p["id"] for p in shown}
        updates = {k: v for k, v in stages.items() if k in known_ids}
        if not updates:
            return True
        seen = _seen_stages()
        if seen is None:
            # Locked. Writing now would drop every other project's entry.
            return False
        merged = {**seen, **updates}
        if merged == seen:
            return True
        try:
            _write_json(Path(SEEN_PATH), {"version": SEEN_VERSION, "stages": merged})
        except OSError:
            logger.warning("Could not save %s", Path(SEEN_PATH).name, exc_info=True)
            return False
        _seen = merged
        return True


# --- Assembly ----------------------------------------------------------------

def _read_shown(config):
    """(projects, session rows, OpenCode rows), without what the user hid.
    Caller holds _lock."""
    sessions = _safely("sessions", status_store.get_sessions, [])
    recent = _safely(
        "recent projects",
        lambda: recent_projects.discover_recent_projects(limit=RECENT_LIMIT), [],
    )
    pos_rows = _safely("personal os", personal_os.list_projects, [])
    opencode_rows = _safely("opencode totals", opencode_sessions.query_token_totals, [])

    # Checked one by one, so a malformed status file costs only its own row.
    rows = [_safely("session", lambda s=s: _session_row(s), None) for s in sessions]
    sessions = [s for s, row in zip(sessions, rows) if row is not None]
    rows = [row for row in rows if row is not None]
    projects = _collect_projects(sessions, recent, pos_rows, opencode_rows)
    _remember_projects(projects)
    # Hiding a project hides its workers too, rather than orphaning them.
    rows = [r for r in rows if r["project_id"] not in config["hidden"]]
    shown = [p for p in projects.values() if p["id"] not in config["hidden"]]
    return shown, rows, opencode_rows


def find_project_root(project_id):
    """The folder of a project the World shows right now, or None.

    The id comes from a web page, so it is only ever compared with the ids
    worked out here and never turned into a path. "unsorted" isn't among them."""
    with _lock:
        shown, _, _ = _read_shown(load_config())
    return next((p["root"] for p in shown if p["id"] == project_id), None)


def get_world(now=None):
    """The current world model. One lock covers the build, so overlapping polls
    share caches instead of racing to fill them."""
    with _lock:
        now = time.time() if now is None else now
        config = load_config()
        shown, rows, opencode_rows = _read_shown(config)
        for project in shown:
            project["harness_type"] = _harness_type(project["root"])

        live_ids = {r["project_id"] for r in rows}
        slots = _update_slots(world_model.order_projects(shown, live_ids))

        model = world_model.build_world(
            projects=shown,
            sessions=rows,
            stages={
                p["id"]: _safely(
                    "harness stage",
                    lambda root=p["root"]: personal_os.read_harness_stage(str(root)), None,
                )
                for p in shown
            },
            history=_safely("history", history_totals, {}),
            opencode_totals=_opencode_totals(opencode_rows),
            config=config,
            slots=slots,
            now=now,
        )
        seen = _seen_stages() or {}
        shown_ids = {p["id"] for p in shown}
        for project in model["projects"]:
            # Unsorted has no stage, whatever a hand-edited file says.
            known = project["id"] in shown_ids
            project["seenStage"] = seen.get(project["id"]) if known else None
        return model
