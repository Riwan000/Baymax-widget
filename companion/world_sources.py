"""Gathers what Rafiq World shows, and remembers where each building stands.

Every source is read on its own and falls back to "nothing" or its last good
answer: a locked database or half-written file may blank one detail, never the
world. Nothing here writes to a project, the harness or a host's own data; the
only file written is world_state.json (building slots).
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
# "All" in practice; discover_recent_projects defaults to 5.
RECENT_LIMIT = 500
# Folders rarely change repo, but one can become a repo while we run.
ROOT_CACHE_SECONDS = 300.0

_lock = threading.RLock()
_root_cache = {}       # raw path -> (checked_at, root or None)
_history_cache = {}    # path, stat and day -> totals (one entry)
_slots = None
_compacted = False


def reset_caches():
    """Forgets everything held in memory (tests, and a config reload)."""
    global _slots, _compacted
    with _lock:
        _root_cache.clear()
        _history_cache.clear()
        _slots = None
        _compacted = False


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
    for project in projects.values():
        project["harness_type"] = _harness_type(project["root"])
    return projects


# --- Sessions and tokens -----------------------------------------------------

def _session_row(session):
    root = _root_of(session.cwd)
    return {
        "id": session.session_id,
        "project_id": _project_id(root) if root is not None else "",
        "host": session.tool or "claude",
        "model": status_store.short_model_label(session.model) if session.model else "",
        "status": session.display_status,
        "current_tool": session.current_tool or "",
        "tokens": session.tokens_in + session.tokens_out,
        "context_window": session.context_window,
        "started_at": session.started_at,
        "updated_at": session.updated_at,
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
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (str(path), stat.st_mtime_ns, stat.st_size, today)
    if key in _history_cache:
        return _history_cache[key]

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
    _history_cache.clear()
    _history_cache[key] = totals
    return totals


def _opencode_totals(rows):
    totals = {}
    for row in rows:
        root = _root_of(row["directory"])
        if root is not None:
            project_id = _project_id(root)
            totals[project_id] = totals.get(project_id, 0) + row["tokens"]
    return totals


# --- Slots -------------------------------------------------------------------

def _load_slots(path):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        slots = json.loads(text)["slots"]
        clean = {k: v for k, v in slots.items() if type(v) is int and v >= 0}
        if len(set(clean.values())) != len(slots):
            raise ValueError("invalid or duplicate slots")
        return clean
    except (ValueError, KeyError, TypeError, AttributeError):
        # Keep the evidence: overwriting it would silently rearrange the world.
        backup = path.with_name(f"{path.stem}.corrupt-{int(time.time())}.json")
        logger.warning("Unreadable %s; keeping it as %s", path.name, backup.name)
        os.replace(path, backup)
        return {}


def _save_slots(path, slots):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps({"version": STATE_VERSION, "slots": slots}, indent=2), encoding="utf-8"
    )
    os.replace(temp, path)


def _update_slots(ordered_ids, may_compact, path=None):
    """Caller holds _lock: FastAPI runs polls on several threads, and two
    interleaved load-assign-save rounds could give one slot to two projects."""
    global _slots, _compacted
    path = Path(path or STATE_PATH)
    if _slots is None:
        _slots = _load_slots(path)
    slots = _slots
    # Once per run, so nothing moves while the user is looking.
    if may_compact and not _compacted:
        slots = world_model.compact_slots(slots, set(ordered_ids))
        _compacted = True
    slots = world_model.assign_slots(slots, ordered_ids)
    if slots != _slots:
        # Used even if saving fails: this run stays stable either way.
        _slots = slots
        _safely("slot save", lambda: _save_slots(path, slots), None)
    return slots


# --- Assembly ----------------------------------------------------------------

def get_world(now=None):
    """The current world model. One lock covers the build, so overlapping polls
    share caches instead of racing to fill them."""
    with _lock:
        now = time.time() if now is None else now
        sessions = _safely("sessions", status_store.get_sessions, [])
        recent = _safely(
            "recent projects",
            lambda: recent_projects.discover_recent_projects(limit=RECENT_LIMIT), [],
        )
        pos_rows = _safely("personal os", personal_os.list_projects, None)
        opencode_rows = _safely("opencode totals", opencode_sessions.query_token_totals, [])
        config = load_config()

        projects = _collect_projects(sessions, recent, pos_rows or [], opencode_rows)
        rows = [_session_row(s) for s in sessions]
        # Hiding a project hides its workers too, rather than orphaning them.
        rows = [r for r in rows if r["project_id"] not in config["hidden"]]
        shown = [p for p in projects.values() if p["id"] not in config["hidden"]]

        live_ids = {r["project_id"] for r in rows}
        # A source that came back empty may just have failed; compacting then
        # would throw away the slots of every project it should have listed.
        complete = bool(recent) and pos_rows is not None
        slots = _update_slots(world_model.order_projects(shown, live_ids), complete)

        return world_model.build_world(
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
