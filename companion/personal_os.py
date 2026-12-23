"""Core service layer for Personal OS v1.0 inside Baymax/Rafiq.

Keeps all business rules in pure, testable Python over the existing SQLite
store (companion.brain.memory) with zero UI or network dependencies:
- Project Firewall (max 3 active commitments; "one enters, one leaves")
- Time-boxed parking (parked_until + park_reason) surfaced only when due
- Priority scoring: (Impact * Alignment * Urgency) / Effort
- Shared normalized repo paths & project types aligned with Rafiq World
- Read-only engineer-harness stage detection (never writes harness files)
"""

from datetime import datetime
import json
from pathlib import Path
import re

from companion import project_location
from companion.brain import memory

MAX_ACTIVE_PROJECTS = 3
VALID_PROJECT_STATES = ("active", "maintenance", "incubation", "archived")
VALID_LANES = ("", "primary", "secondary", "protected")
# Matches Rafiq World's building architecture types (ideas/rafiq-world-prd.md).
VALID_PROJECT_TYPES = ("startup", "client", "side", "research", "portfolio", "default")
VALID_IDEA_STATUSES = ("inbox", "promoted", "deferred", "dropped")
VALID_RESUME_COSTS = ("low", "medium", "high")
DEFAULT_MIRROR_DIR = Path(__file__).resolve().parent / "data" / "notes" / "personal_os"

OPERATING_RULES_MD = """# Personal OS — Operating Rules

> Generated one-way mirror from SQLite. Edit state via CLI or Baymax UI.

1. Maximum three active work commitments.
2. New ideas enter the inbox, never the current session.
3. One primary project per deep-work session.
4. Every session starts with a defined deliverable.
5. Every session ends with a saved context snapshot.
6. AI agents work against explicit task contracts.
7. No new tool unless it solves a demonstrated bottleneck.
8. Every week must produce tangible output.
9. Don't measure success by screen time.
10. Review parked items and remove unnecessary commitments every Sunday.
"""

# Kept aligned with engineer-harness/mcp-server/stages.py slugs.
HARNESS_STAGE_SLUGS = {
    1: "problem-discovery",
    2: "requirements-antigoals",
    3: "prd",
    4: "technical-design",
    5: "repo-foundation",
    6: "walking-skeleton",
    7: "domain-execution",
    8: "production-readiness",
    9: "postmortem-improvement",
}


class FirewallError(ValueError):
    """Raised when an operation would break the max-3-active Project Firewall."""


def slugify(text):
    """Turns a project name into a stable lowercase hyphenated slug."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return cleaned or "project"


def normalize_repo_path(repo_path):
    """Normalizes a repo path (forward slashes, lowercased) to match Rafiq World.

    Returns '' for empty input so non-code commitments (like an income lane)
    stay clean instead of resolving to the current working directory.
    """
    raw = str(repo_path or "").strip()
    if not raw:
        return ""
    try:
        resolved = str(Path(raw).expanduser().resolve())
    except Exception:
        resolved = raw
    return resolved.replace("\\", "/").rstrip("/").lower()


def _validate_date_str(value):
    """Normalizes an optional YYYY-MM-DD parking date. Empty string means none."""
    text = str(value or "").strip()
    if not text:
        return ""
    datetime.strptime(text, "%Y-%m-%d")
    return text


def _today_str(as_of=None):
    if as_of:
        return _validate_date_str(as_of)
    return datetime.now().strftime("%Y-%m-%d")


# --- Project Firewall ------------------------------------------------------


def upsert_project(
    name,
    slug=None,
    state="incubation",
    lane="",
    project_type="default",
    objective="",
    current_milestone="",
    repo_path="",
    parked_until="",
    park_reason="",
    swap_out_slug=None,
    db_path=None,
):
    """Creates or updates a project while enforcing the max-3-active firewall.

    If promoting a new project to 'active' would exceed MAX_ACTIVE_PROJECTS,
    pass swap_out_slug to park an existing active project to 'incubation' in
    the same step ("one enters, one leaves").
    """
    if state not in VALID_PROJECT_STATES:
        raise ValueError(f"Invalid project state: {state}")
    if lane not in VALID_LANES:
        raise ValueError(f"Invalid project lane: {lane}")
    if project_type not in VALID_PROJECT_TYPES:
        raise ValueError(f"Invalid project type: {project_type}")

    proj_slug = slugify(slug or name)
    date_str = _validate_date_str(parked_until)
    norm_path = normalize_repo_path(repo_path)

    existing = memory.get_pos_project(proj_slug, db_path=db_path)
    already_active = existing is not None and existing["state"] == "active"

    if state == "active" and not already_active:
        _enforce_active_cap(proj_slug, swap_out_slug=swap_out_slug, db_path=db_path)

    # Clear parking metadata when a project becomes active again.
    if state == "active":
        date_str = ""
        park_reason = ""

    return memory.upsert_pos_project(
        slug=proj_slug,
        name=name,
        state=state,
        lane=lane,
        project_type=project_type,
        objective=objective,
        current_milestone=current_milestone,
        repo_path=norm_path,
        parked_until=date_str,
        park_reason=(park_reason or "").strip(),
        db_path=db_path,
    )


def set_project_state(
    slug,
    state,
    parked_until="",
    park_reason="",
    swap_out_slug=None,
    db_path=None,
):
    """Moves an existing project between firewall states."""
    if state not in VALID_PROJECT_STATES:
        raise ValueError(f"Invalid project state: {state}")
    proj_slug = slugify(slug)
    existing = memory.get_pos_project(proj_slug, db_path=db_path)
    if existing is None:
        raise KeyError(f"Unknown project: {proj_slug}")

    date_str = _validate_date_str(parked_until)
    reason = (park_reason or "").strip()

    if state == "active" and existing["state"] != "active":
        _enforce_active_cap(proj_slug, swap_out_slug=swap_out_slug, db_path=db_path)
        date_str = ""
        reason = ""

    return memory.update_pos_project_state(
        proj_slug,
        state=state,
        parked_until=date_str,
        park_reason=reason,
        db_path=db_path,
    )


def park_project(slug, parked_until="", park_reason="", db_path=None):
    """Moves a project to 'incubation' with an optional wake-up date and reason."""
    return set_project_state(
        slug,
        state="incubation",
        parked_until=parked_until,
        park_reason=park_reason,
        db_path=db_path,
    )


def _enforce_active_cap(entering_slug, swap_out_slug=None, db_path=None):
    active = memory.list_pos_projects(state="active", db_path=db_path)
    active_slugs = [p["slug"] for p in active if p["slug"] != entering_slug]
    if len(active_slugs) < MAX_ACTIVE_PROJECTS:
        return
    if swap_out_slug:
        out_slug = slugify(swap_out_slug)
        if out_slug not in active_slugs:
            raise FirewallError(
                f"Cannot swap out '{out_slug}': it is not currently active ({', '.join(active_slugs)})."
            )
        memory.update_pos_project_state(
            out_slug,
            state="incubation",
            parked_until="",
            park_reason=f"Paused to make room for {entering_slug}",
            db_path=db_path,
        )
        return
    raise FirewallError(
        f"Project Firewall allows at most {MAX_ACTIVE_PROJECTS} active projects "
        f"({', '.join(active_slugs)}). Pause or swap one out first."
    )


def list_projects(state=None, include_stage=False, db_path=None):
    """Lists projects, optionally attaching read-only engineer-harness stage info."""
    rows = memory.list_pos_projects(state=state, db_path=db_path)
    if include_stage:
        for row in rows:
            row["harness_stage"] = read_harness_stage(row.get("repo_path") or "")
    return rows


# --- Idea Admission Inbox & Parking ----------------------------------------


def capture_idea(
    title,
    problem="",
    estimated_value=3,
    suggested_project="",
    parked_until="",
    park_reason="",
    db_path=None,
):
    """Captures an uncommitted idea into the inbox without touching active work."""
    cleaned = (title or "").strip()
    if not cleaned:
        raise ValueError("Idea title cannot be empty.")
    date_str = _validate_date_str(parked_until)
    status = "deferred" if date_str else "inbox"
    return memory.add_pos_idea(
        title=cleaned,
        problem=problem,
        estimated_value=estimated_value,
        suggested_project=slugify(suggested_project) if suggested_project else "",
        status=status,
        parked_until=date_str,
        park_reason=park_reason,
        db_path=db_path,
    )


def review_idea(idea_id, status, parked_until="", park_reason="", db_path=None):
    """Moves an idea to inbox, promoted, deferred (parked), or dropped."""
    if status not in VALID_IDEA_STATUSES:
        raise ValueError(f"Invalid idea status: {status}")
    date_str = _validate_date_str(parked_until) if status == "deferred" else ""
    reason = (park_reason or "").strip() if status in ("deferred", "dropped") else ""
    updated = memory.update_pos_idea(
        idea_id,
        status=status,
        parked_until=date_str,
        park_reason=reason,
        db_path=db_path,
    )
    if updated is None:
        raise KeyError(f"Unknown idea id: {idea_id}")
    return updated


def park_idea(idea_id, parked_until="", park_reason="", db_path=None):
    """Parks an idea as 'deferred' until a wake-up date or condition."""
    return review_idea(
        idea_id,
        status="deferred",
        parked_until=parked_until,
        park_reason=park_reason,
        db_path=db_path,
    )


def get_due_for_review(as_of=None, db_path=None):
    """Returns parked projects and deferred ideas whose wake-up date has arrived.

    Items with a future parked_until date stay out of sight until Sunday review
    reaches them, keeping the daily surface calm.
    """
    cutoff = _today_str(as_of)
    due_projects = [
        p
        for p in memory.list_pos_projects(state="incubation", db_path=db_path)
        if p.get("parked_until") and p["parked_until"] <= cutoff
    ]
    due_ideas = [
        i
        for i in memory.list_pos_ideas(status="deferred", db_path=db_path)
        if i.get("parked_until") and i["parked_until"] <= cutoff
    ]
    return {
        "as_of": cutoff,
        "projects": due_projects,
        "ideas": due_ideas,
    }


# --- Priority & Decision Engine --------------------------------------------


def compute_priority_score(impact=3, alignment=3, urgency=3, effort=3):
    """Computes (Impact * Alignment * Urgency) / Effort with inputs clamped 1..5."""
    i = max(1, min(5, int(impact)))
    a = max(1, min(5, int(alignment)))
    u = max(1, min(5, int(urgency)))
    e = max(1, min(5, int(effort)))
    return round((i * a * u) / float(e), 2)


def get_daily_plan(date_str=None, db_path=None):
    """Returns the daily commitment rule view: 1 primary + up to 2 supporting tasks.

    Blocked tasks (non-empty blocker) are kept visible in their own list instead
    of taking a daily commitment slot.
    """
    todos = memory.get_todos(status="open", date_str=date_str, db_path=db_path)
    scored = []
    for item in todos:
        enriched = dict(item)
        enriched["priority_score"] = compute_priority_score(
            impact=item.get("impact", 3),
            alignment=item.get("alignment", 3),
            urgency=item.get("urgency", 3),
            effort=item.get("effort", 3),
        )
        scored.append(enriched)

    unblocked = [t for t in scored if not (t.get("blocker") or "").strip()]
    blocked = [t for t in scored if (t.get("blocker") or "").strip()]

    # Must-win always comes first; otherwise highest priority score, oldest first.
    sort_key = lambda t: (not t["is_must_win"], -t["priority_score"], t["id"])
    unblocked.sort(key=sort_key)
    blocked.sort(key=lambda t: (-t["priority_score"], t["id"]))

    primary = unblocked[0] if unblocked else None
    supporting = unblocked[1:3] if len(unblocked) > 1 else []
    return {
        "primary": primary,
        "supporting": supporting,
        "blocked": blocked,
        "all_ranked": unblocked + blocked,
    }


# --- Read-only Engineer Harness Reader -------------------------------------


# state file path -> (mtime_ns, size, parsed state). World asks for every
# project's stage every 2s, and the last good answer covers a read that lands
# while the harness is rewriting the file.
_harness_state_cache = {}


def _load_harness_state(state_path):
    """(state or None, is_current) for one harness state file."""
    cached = _harness_state_cache.get(state_path)
    try:
        stat = state_path.stat()
        if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
            return cached[2], True
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("harness state is not an object")
    except (OSError, ValueError):
        return (cached[2], False) if cached else (None, False)
    _harness_state_cache[state_path] = (stat.st_mtime_ns, stat.st_size, state)
    return state, True


def read_harness_stage(repo_path):
    """Reads engineer-harness stage metadata strictly read-only.

    Follows Rafiq World's rule: never write to .engineer-harness.json or
    state.json, and degrade cleanly to None when absent or unreadable.
    `source` is "harness", "stale" (last known answer, file now unreadable) or
    "marker_only" (managed, but no state found).

    The state is not in the project folder: for a git project the harness keeps
    it in the shared git dir. Looking only beside the marker, as this first
    did, found no stage for any real project."""
    raw = str(repo_path or "").strip()
    if not raw:
        return None
    marker = Path(raw) / project_location.HARNESS_MARKER
    if not marker.is_file():
        return None

    try:
        marker_data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # The marker existing is what makes a project managed. Its content only
        # adds the profile, so a half-written one must not lose the stage.
        marker_data = {}

    state_dir = project_location.harness_state_dir(raw)
    state_data, is_current = (
        _load_harness_state(state_dir / "state.json") if state_dir else (None, False)
    )
    if state_data is None:
        return {
            "managed": True,
            "stage_id": None,
            "slug": "",
            "profile": marker_data.get("profile", "") if isinstance(marker_data, dict) else "",
            "source": "marker_only",
        }

    stage_id = state_data.get("currentStage")
    try:
        stage_int = int(stage_id) if stage_id is not None else None
    except Exception:
        stage_int = None

    return {
        "managed": True,
        "stage_id": stage_int,
        "slug": HARNESS_STAGE_SLUGS.get(stage_int, ""),
        "profile": state_data.get("profile") or "",
        "stage_started_at": state_data.get("stageStartedAt") or "",
        "source": "harness" if is_current else "stale",
    }


# --- Context Handoffs & YAML Task Contracts --------------------------------


def save_handoff(
    project_slug,
    what_i_was_doing="",
    what_changed="",
    current_state="",
    blocker="",
    next_action="",
    relevant_files="",
    resume_cost="low",
    db_path=None,
    mirror_dir=None,
):
    """Saves a project session handoff snapshot and refreshes its STATE.md mirror."""
    slug = slugify(project_slug)
    cost = str(resume_cost or "low").strip().lower()
    if cost not in VALID_RESUME_COSTS:
        cost = "low"
    snap = memory.add_pos_snapshot(
        project_slug=slug,
        what_i_was_doing=(what_i_was_doing or "").strip(),
        what_changed=(what_changed or "").strip(),
        current_state=(current_state or "").strip(),
        blocker=(blocker or "").strip(),
        next_action=(next_action or "").strip(),
        relevant_files=(relevant_files or "").strip(),
        resume_cost=cost,
        db_path=db_path,
    )
    if mirror_dir is not None:
        export_mirrors(mirror_dir=mirror_dir, db_path=db_path)
    return snap


def build_task_contract(todo_id, acceptance_criteria=None, db_path=None):
    """Builds a bounded YAML agent task contract from a todo item and its STATE.md."""
    todos = memory.get_todos(status="open", date_str=None, db_path=db_path)
    item = next((t for t in todos if t["id"] == int(todo_id)), None)
    if item is None:
        raise KeyError(f"Open todo not found: {todo_id}")
    slug = slugify(item.get("project") or "general")
    state_rel = f"companion/data/notes/personal_os/projects/{slug}/STATE.md"
    criteria = list(acceptance_criteria or [])
    if not criteria:
        criteria = ["Deliverable matches objective", "Verification checks pass"]
    criteria_lines = "\n".join(f"    - {c}" for c in criteria)
    objective = (item["title"] or "").replace('"', '\\"')
    yaml_text = (
        "task:\n"
        f"  id: POS-{item['id']}\n"
        f"  project: {slug}\n"
        f'  objective: "{objective}"\n'
        "  expected_output:\n"
        "    - Working implementation or deliverable\n"
        "    - Verification report\n"
        "    - Session handoff update\n"
        "  constraints:\n"
        "    - Follow project STATE.md and repository conventions\n"
        "    - Do not modify unrelated modules or expand scope without approval\n"
        "  context:\n"
        f"    - {state_rel}\n"
        "  acceptance_criteria:\n"
        f"{criteria_lines}\n"
        "  agent:\n"
        "    role: implementation\n"
        "    autonomy: bounded\n"
        "  reporting:\n"
        "    - Files changed\n"
        "    - Tests executed\n"
        "    - Known limitations\n"
        "    - Next recommended action\n"
    )
    return {
        "todo": item,
        "project_slug": slug,
        "state_path": state_rel,
        "yaml": yaml_text,
    }


def build_weekly_review_context(as_of=None, db_path=None):
    """Collects structured markdown context for weekly reviews (CLI & Ollama)."""
    active = list_projects(state="active", include_stage=True, db_path=db_path)
    due = get_due_for_review(as_of=as_of, db_path=db_path)
    outputs = memory.list_pos_outputs(limit=30, db_path=db_path)
    inbox = memory.list_pos_ideas(status="inbox", db_path=db_path)

    lines = [f"As of: {due['as_of']}", "", "### Active Projects"]
    if active:
        for p in active:
            stage = p.get("harness_stage") or {}
            stage_txt = f" [S{stage['stage_id']}]" if stage.get("stage_id") else ""
            lines.append(f"- {p['name']} ({p['project_type']}{stage_txt}) — {p['objective'] or 'no objective'}")
    else:
        lines.append("- None")

    lines.extend(["", "### Recent Outputs"])
    if outputs:
        for o in outputs[:10]:
            lines.append(
                f"- [{o['project_slug']}] Output: {o['output'] or '-'} | Outcome: {o['outcome'] or '-'} | Impact: {o['impact'] or '-'}"
            )
    else:
        lines.append("- None recorded")

    lines.extend(["", "### Due Parked Items"])
    if due["projects"] or due["ideas"]:
        for p in due["projects"]:
            lines.append(f"- Project: {p['name']} (until {p['parked_until']}) — {p['park_reason'] or 'no reason'}")
        for i in due["ideas"]:
            lines.append(f"- Idea #{i['id']}: {i['title']} (until {i['parked_until']}) — {i['park_reason'] or 'no reason'}")
    else:
        lines.append("- None due")

    lines.extend(["", f"### Open Inbox Ideas ({len(inbox)})"])
    for i in inbox[:10]:
        lines.append(f"- #{i['id']} (v{i['estimated_value']}): {i['title']}")
    return "\n".join(lines) + "\n"


# --- One-way Markdown Mirrors ----------------------------------------------
#
# Matches companion/todo.py: SQLite stays the source of truth so concurrent
# CLI/UI writes never collide, while these plain markdown files let every AI
# agent (Claude Code, Antigravity, OpenCode) read context directly from disk.


def _safe_write_text(path, content):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return True
    except Exception:
        return False


def _render_project_state_md(project, snapshot):
    stage = read_harness_stage(project.get("repo_path") or "")
    lines = [
        f"# {project['name'].upper()} — CURRENT STATE",
        "",
        "> One-way mirror from SQLite. Update via `scripts/pos_cli.py handoff` or Baymax UI.",
        "",
        f"- **Slug:** `{project['slug']}`",
        f"- **State:** `{project['state']}`",
        f"- **Type:** `{project['project_type']}`",
    ]
    if project.get("lane"):
        lines.append(f"- **Lane:** `{project['lane']}`")
    if project.get("repo_path"):
        lines.append(f"- **Repo:** `{project['repo_path']}`")
    if stage and stage.get("stage_id"):
        lines.append(f"- **Harness Stage:** `S{stage['stage_id']} {stage['slug']}`")
    if project.get("parked_until"):
        lines.append(f"- **Parked Until:** `{project['parked_until']}` ({project.get('park_reason') or 'no reason'})")

    lines.extend(["", "## Objective", project.get("objective") or "_Not set yet._"])
    lines.extend(["", "## Current Milestone", project.get("current_milestone") or "_Not set yet._"])

    if snapshot:
        lines.extend([
            "",
            "## Latest Session Handoff",
            f"- **What I was doing:** {snapshot.get('what_i_was_doing') or '-'}",
            f"- **What changed:** {snapshot.get('what_changed') or '-'}",
            f"- **Current state:** {snapshot.get('current_state') or '-'}",
            f"- **Blocker:** {snapshot.get('blocker') or 'None'}",
            f"- **Next action:** {snapshot.get('next_action') or '-'}",
            f"- **Relevant files:** {snapshot.get('relevant_files') or '-'}",
            f"- **Resume cost:** `{snapshot.get('resume_cost') or 'low'}`",
        ])
    else:
        lines.extend(["", "## Latest Session Handoff", "_No handoff saved yet._"])
    return "\n".join(lines) + "\n"


def export_mirrors(mirror_dir=DEFAULT_MIRROR_DIR, db_path=None):
    """Writes OPERATING_RULES.md, PROJECT_REGISTRY.md, INBOX.md, and STATE.md mirrors.

    Never raises on filesystem errors so callers never lose a database write.
    Returns a dict with written file count.
    """
    base = Path(mirror_dir)
    written = 0

    if _safe_write_text(base / "OPERATING_RULES.md", OPERATING_RULES_MD):
        written += 1

    projects = list_projects(include_stage=True, db_path=db_path)
    reg_lines = [
        "# Personal OS — Project Registry",
        "",
        f"> Generated one-way mirror · Max active commitments: **{MAX_ACTIVE_PROJECTS}**",
        "",
    ]
    for state in VALID_PROJECT_STATES:
        group = [p for p in projects if p["state"] == state]
        reg_lines.append(f"## {state.title()} ({len(group)})")
        if not group:
            reg_lines.append("_None._")
        for p in group:
            stage = p.get("harness_stage") or {}
            stage_tag = f" · S{stage['stage_id']}" if stage.get("stage_id") else ""
            park_tag = f" · parked until {p['parked_until']}" if p.get("parked_until") else ""
            reason_tag = f" ({p['park_reason']})" if p.get("park_reason") else ""
            reg_lines.append(
                f"- **{p['name']}** (`{p['slug']}`, {p['project_type']}{stage_tag}){park_tag}{reason_tag}"
            )
        reg_lines.append("")
    if _safe_write_text(base / "PROJECT_REGISTRY.md", "\n".join(reg_lines)):
        written += 1

    ideas = memory.list_pos_ideas(db_path=db_path)
    inbox_lines = [
        "# Personal OS — Idea Inbox",
        "",
        "> Capture ideas immediately. Do not start implementing until Sunday review.",
        "",
    ]
    for status in ("inbox", "deferred", "promoted", "dropped"):
        group = [i for i in ideas if i["status"] == status]
        inbox_lines.append(f"## {status.title()} ({len(group)})")
        if not group:
            inbox_lines.append("_None._")
        for i in group:
            park_tag = f" · revisit {i['parked_until']}" if i.get("parked_until") else ""
            prob = f" — {i['problem']}" if i.get("problem") else ""
            inbox_lines.append(f"- #{i['id']} [v{i['estimated_value']}] **{i['title']}**{park_tag}{prob}")
        inbox_lines.append("")
    if _safe_write_text(base / "INBOX.md", "\n".join(inbox_lines)):
        written += 1

    for proj in projects:
        snap = memory.get_latest_pos_snapshot(proj["slug"], db_path=db_path)
        state_md = _render_project_state_md(proj, snap)
        if _safe_write_text(base / "projects" / proj["slug"] / "STATE.md", state_md):
            written += 1

    return {"mirror_dir": str(base), "written": written}


# --- Drift Warnings & Known Project Discovery ------------------------------


def find_parked_session_warnings(sessions, db_path=None):
    """Returns gentle warnings for live sessions running inside parked projects.

    Never raises or blocks anything: it only compares already-known session
    metadata (cwd / project name) against projects in 'incubation'.
    """
    try:
        parked = memory.list_pos_projects(state="incubation", db_path=db_path)
    except Exception:
        return []
    if not parked or not sessions:
        return []

    by_path = {p["repo_path"]: p for p in parked if p.get("repo_path")}
    by_slug = {p["slug"]: p for p in parked if p.get("slug")}
    warnings = []
    seen = set()

    for s in sessions:
        status = getattr(s, "display_status", None) or getattr(s, "status", "")
        if status in ("finished", "offline", "stale"):
            continue
        cwd_norm = normalize_repo_path(getattr(s, "cwd", "") or "")
        proj_slug = slugify(getattr(s, "project", "") or "")
        matched = None
        if cwd_norm:
            for parked_path, proj in by_path.items():
                if cwd_norm == parked_path or cwd_norm.startswith(parked_path + "/"):
                    matched = proj
                    break
        if matched is None and proj_slug in by_slug:
            matched = by_slug[proj_slug]
        if matched is not None and matched["slug"] not in seen:
            seen.add(matched["slug"])
            until = matched.get("parked_until") or "unscheduled"
            reason = matched.get("park_reason") or ""
            warnings.append({
                "slug": matched["slug"],
                "name": matched["name"],
                "parked_until": matched.get("parked_until") or "",
                "park_reason": reason,
                "session_project": getattr(s, "project", "") or "",
                "message": (
                    f"{matched['name']} is parked until {until}"
                    + (f" ({reason})" if reason else "")
                    + " — working on this intentionally?"
                ),
            })
    return warnings


def get_known_projects(recent_projects_list=None, db_path=None):
    """Combines Personal OS projects and recent repo paths for UI dropdowns."""
    merged = {}
    for p in memory.list_pos_projects(db_path=db_path):
        merged[p["slug"]] = {
            "slug": p["slug"],
            "name": p["name"],
            "state": p["state"],
            "repo_path": p.get("repo_path") or "",
            "source": "personal_os",
        }
    for item in recent_projects_list or []:
        path_str = item.get("path") if isinstance(item, dict) else str(item)
        name = (item.get("name") if isinstance(item, dict) else "") or Path(path_str).name
        slug = slugify(name)
        if slug not in merged:
            merged[slug] = {
                "slug": slug,
                "name": name,
                "state": "",
                "repo_path": normalize_repo_path(path_str),
                "source": "recent",
            }
    return sorted(merged.values(), key=lambda x: (x["source"] != "personal_os", x["name"].lower()))
