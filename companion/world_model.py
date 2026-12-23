"""Turns sessions, projects and stages into the Rafiq World model.

Pure functions only: no files, no clock, no database. Everything that can fail
lives in world_sources.py, so what the world shows can be tested exactly.
"""

from companion.personal_os import HARNESS_STAGE_SLUGS, VALID_PROJECT_TYPES

UNSORTED_ID = "unsorted"
UNSORTED_NAME = "Unsorted"
DEFAULT_TYPE = "default"
# A project we know nothing about has code being worked on; an empty plot would
# claim it had not started. `source: "default"` marks it as a guess.
DEFAULT_STAGE_ID = 7
BUILD_STAGE_ID = 7
BUILD_PROGRESS_PLACEHOLDER = 0.5
DONE_SECONDS = 3.0

# Tool names from all three hosts, lowercased.
EDIT_TOOLS = frozenset({
    "edit", "write", "multiedit", "notebookedit", "apply_patch", "patch",
    "write_to_file", "replace_file_content", "multi_replace_file_content",
})

# Most urgent first; a building shows its most urgent session.
STATE_ORDER = ("permission", "editing", "running", "thinking", "done", "stale", "idle", "offline")


def derive_state(status, current_tool, updated_at, now):
    """Maps a session's display_status to a worker state.

    "thinking" is only certain before a turn's first tool: the Claude hook
    leaves the last tool set between calls. OpenCode never reports `finished`,
    so its "done" moment is spotted by the client as running -> idle."""
    if status == "permission":
        return "permission"
    if status == "running":
        if not current_tool:
            return "thinking"
        return "editing" if current_tool.lower() in EDIT_TOOLS else "running"
    if status == "finished":
        return "done" if now - updated_at <= DONE_SECONDS else "idle"
    if status == "stale":
        return "stale"
    return "idle"


def pick_type(*candidates):
    """First real type as (type, source). A stored "default" means nobody chose
    one, so it must not hide a real answer from a later source."""
    for source, value in candidates:
        if value in VALID_PROJECT_TYPES and value != DEFAULT_TYPE:
            return value, source
    return DEFAULT_TYPE, "default"


def pick_stage(override, harness):
    stage_id, source = DEFAULT_STAGE_ID, "default"
    if harness and harness.get("stage_id") in HARNESS_STAGE_SLUGS:
        stage_id, source = harness["stage_id"], harness.get("source") or "harness"
    if override in HARNESS_STAGE_SLUGS:
        stage_id, source = override, "manual"
    if stage_id == BUILD_STAGE_ID:
        progress = BUILD_PROGRESS_PLACEHOLDER
    else:
        progress = 1.0 if stage_id > BUILD_STAGE_ID else 0.0
    return {
        "id": stage_id,
        "slug": HARNESS_STAGE_SLUGS[stage_id],
        "progress": progress,
        "source": source,
    }


def assign_slots(slots, project_ids):
    """Gives each new project the lowest free slot and never moves an old one,
    so buildings stay where the user remembers them. Returns a new dict."""
    result = dict(slots)
    used = set(result.values())
    free = 0
    for project_id in project_ids:
        if project_id in result:
            continue
        while free in used:
            free += 1
        result[project_id] = free
        used.add(free)
    return result


def compact_slots(slots, shown_ids):
    """Closes gaps once empty slots outnumber shown projects, keeping order."""
    shown = [pid for pid in sorted(slots, key=slots.get) if pid in shown_ids]
    if len(slots) - len(shown) <= len(shown):
        return dict(slots)
    return {project_id: index for index, project_id in enumerate(shown)}


def _session_entry(session, now):
    # No prompt, task, alert or tool detail: the payload stays free of user text.
    return {
        "id": session["id"],
        "host": session["host"],
        "model": session["model"],
        "state": derive_state(
            session["status"], session["current_tool"], session["updated_at"], now
        ),
        "tool": session["current_tool"],
        "tokens": session["tokens"],
        "contextWindow": session["context_window"],
        "startedAt": session["started_at"],
        "updatedAt": session["updated_at"],
        "canApprove": session["can_approve"],
        "canFocus": session["can_focus"],
    }


def _summary_state(sessions):
    return min((s["state"] for s in sessions), key=STATE_ORDER.index, default="offline")


def _token_totals(project, history, opencode_totals):
    hooks = history.get(project["folder"].lower(), {})
    return {
        "lifetime": hooks.get("lifetime", 0) + opencode_totals.get(project["id"], 0),
        "today": hooks.get("today", 0),
        # History only knows folder names, so same-named folders share a total.
        "approximate": True,
    }


def order_projects(projects, live_ids):
    """Order for handing out new slots: live first, then most recently used."""
    return [
        p["id"] for p in sorted(
            projects,
            key=lambda p: (p["id"] not in live_ids, -p["last_used"], p["id"]),
        )
    ]


def build_world(projects, sessions, stages, history, opencode_totals, config, slots, now):
    """Builds the whole model.

    projects: dicts with id, name, folder, last_used, pos_type, harness_type
    sessions: dicts with project_id ("" when the folder is unknown)
    stages / opencode_totals / slots: keyed by project id
    history: keyed by lowercased folder name"""
    by_project = {}
    for session in sessions:
        by_project.setdefault(session["project_id"] or UNSORTED_ID, []).append(
            _session_entry(session, now)
        )

    result = []
    for project in projects:
        override = config["projects"].get(project["id"], {})
        live = by_project.get(project["id"], [])
        project_type, type_source = pick_type(
            ("manual", override.get("type")),
            ("personal_os", project["pos_type"]),
            ("harness", project["harness_type"]),
        )
        result.append({
            "id": project["id"],
            "name": override.get("displayName") or project["name"],
            "type": project_type,
            "typeSource": type_source,
            "stage": pick_stage(override.get("stage"), stages.get(project["id"])),
            "tokens": _token_totals(project, history, opencode_totals),
            "slot": slots.get(project["id"]),
            "state": _summary_state(live),
            "lastUsedAt": project["last_used"],
            "sessions": live,
        })

    result.sort(key=lambda p: (p["slot"] is None, p["slot"] or 0, p["id"]))
    unsorted = by_project.get(UNSORTED_ID)
    if unsorted:
        # Not a project: it has no stage or slot, and sits by the plaza.
        result.append({
            "id": UNSORTED_ID,
            "name": UNSORTED_NAME,
            "type": DEFAULT_TYPE,
            "typeSource": "default",
            "stage": None,
            "tokens": {"lifetime": 0, "today": 0, "approximate": True},
            "slot": None,
            "state": _summary_state(unsorted),
            "lastUsedAt": now,
            "sessions": unsorted,
        })
    return {"generatedAt": now, "projects": result}
