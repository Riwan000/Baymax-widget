"""Lightweight CLI for Personal OS v1.0 inside Baymax/Rafiq.

Examples:
    .venv\\Scripts\\python.exe scripts\\pos_cli.py status
    .venv\\Scripts\\python.exe scripts\\pos_cli.py capture "Voice inbox" --problem "Slow mobile capture" --ai
    .venv\\Scripts\\python.exe scripts\\pos_cli.py project-add HireHoo --state active --lane primary --type startup
    .venv\\Scripts\\python.exe scripts\\pos_cli.py park inferly --until 2027-01-15 --reason "After HireHoo pilot"
    .venv\\Scripts\\python.exe scripts\\pos_cli.py handoff hirehoo --notes "Sent 10 outreach messages; next: follow up"
    .venv\\Scripts\\python.exe scripts\\pos_cli.py contract 1 --ai
    .venv\\Scripts\\python.exe scripts\\pos_cli.py due
    .venv\\Scripts\\python.exe scripts\\pos_cli.py review --ai
    .venv\\Scripts\\python.exe scripts\\pos_cli.py sync
"""

import argparse
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from companion import personal_os, personal_os_llm
from companion.brain import memory


def _db_and_mirror(args):
    db_path = Path(args.db) if args.db else memory.DB_PATH
    mirror_dir = Path(args.mirror_dir) if args.mirror_dir else personal_os.DEFAULT_MIRROR_DIR
    return db_path, mirror_dir


def cmd_status(args):
    db_path, _ = _db_and_mirror(args)
    active = personal_os.list_projects(state="active", include_stage=True, db_path=db_path)
    plan = personal_os.get_daily_plan(db_path=db_path)
    due = personal_os.get_due_for_review(db_path=db_path)

    print(f"Active projects ({len(active)}/{personal_os.MAX_ACTIVE_PROJECTS}):")
    if not active:
        print("  (none)")
    for p in active:
        stage = p.get("harness_stage") or {}
        stage_txt = f" [S{stage['stage_id']}]" if stage.get("stage_id") else ""
        print(f"  - {p['name']} ({p['slug']}, {p['project_type']}{stage_txt})")

    print("\nToday's commitment:")
    if plan["primary"]:
        t = plan["primary"]
        print(f"  PRIMARY: #{t['id']} [{t['priority_score']}] {t['title']}")
    else:
        print("  PRIMARY: (none)")
    for t in plan["supporting"]:
        print(f"  SUPPORT: #{t['id']} [{t['priority_score']}] {t['title']}")
    if plan["blocked"]:
        print(f"  BLOCKED ({len(plan['blocked'])}): " + ", ".join(f"#{t['id']}" for t in plan["blocked"]))

    due_count = len(due["projects"]) + len(due["ideas"])
    if due_count:
        print(f"\nDue for Sunday review: {due_count} parked item(s) (run: pos_cli.py due)")


def cmd_project_add(args):
    db_path, mirror_dir = _db_and_mirror(args)
    proj = personal_os.upsert_project(
        name=args.name,
        slug=args.slug,
        state=args.state,
        lane=args.lane,
        project_type=args.type,
        objective=args.objective,
        current_milestone=args.milestone,
        repo_path=args.repo,
        parked_until=args.until,
        park_reason=args.reason,
        swap_out_slug=args.swap_out,
        db_path=db_path,
    )
    personal_os.export_mirrors(mirror_dir=mirror_dir, db_path=db_path)
    print(f"Saved project '{proj['name']}' ({proj['slug']}) -> {proj['state']}")


def cmd_park(args):
    db_path, mirror_dir = _db_and_mirror(args)
    proj = personal_os.park_project(
        args.slug,
        parked_until=args.until,
        park_reason=args.reason,
        db_path=db_path,
    )
    personal_os.export_mirrors(mirror_dir=mirror_dir, db_path=db_path)
    print(f"Parked '{proj['slug']}' until {proj['parked_until'] or 'unscheduled'}")


def cmd_capture(args):
    db_path, mirror_dir = _db_and_mirror(args)
    problem = args.problem
    value = args.value
    project = args.project
    source = "manual"
    if args.ai:
        active = [p["slug"] for p in personal_os.list_projects(state="active", db_path=db_path)]
        triage = personal_os_llm.draft_idea_triage(args.title, problem=problem, active_projects=active)
        problem = problem or triage["problem"]
        value = triage["estimated_value"] if args.value is None else args.value
        project = project or triage["suggested_project"]
        source = triage["source"]
    idea = personal_os.capture_idea(
        args.title,
        problem=problem or "",
        estimated_value=value if value is not None else 3,
        suggested_project=project or "",
        parked_until=args.until,
        park_reason=args.reason,
        db_path=db_path,
    )
    personal_os.export_mirrors(mirror_dir=mirror_dir, db_path=db_path)
    print(f"Captured idea #{idea['id']} ({idea['status']}, v{idea['estimated_value']}, via {source}): {idea['title']}")


def cmd_due(args):
    db_path, _ = _db_and_mirror(args)
    due = personal_os.get_due_for_review(as_of=args.as_of, db_path=db_path)
    print(f"Parked items due as of {due['as_of']}:")
    if not due["projects"] and not due["ideas"]:
        print("  (none)")
        return
    for p in due["projects"]:
        print(f"  [PROJECT] {p['slug']} (until {p['parked_until']}) — {p['park_reason']}")
    for i in due["ideas"]:
        print(f"  [IDEA #{i['id']}] {i['title']} (until {i['parked_until']}) — {i['park_reason']}")


def cmd_handoff(args):
    db_path, mirror_dir = _db_and_mirror(args)
    if args.ai and args.notes:
        draft = personal_os_llm.draft_handoff(args.project, args.notes)
        snap = personal_os.save_handoff(
            args.project,
            what_i_was_doing=draft["what_i_was_doing"],
            what_changed=draft["what_changed"],
            current_state=draft["current_state"],
            blocker=args.blocker or draft["blocker"],
            next_action=args.next_action or draft["next_action"],
            relevant_files=args.files or draft["relevant_files"],
            resume_cost=draft["resume_cost"],
            db_path=db_path,
            mirror_dir=mirror_dir,
        )
        source = draft["source"]
    else:
        snap = personal_os.save_handoff(
            args.project,
            what_i_was_doing=args.notes,
            what_changed=args.changed,
            current_state=args.state,
            blocker=args.blocker,
            next_action=args.next_action,
            relevant_files=args.files,
            resume_cost=args.resume_cost,
            db_path=db_path,
            mirror_dir=mirror_dir,
        )
        source = "manual"
    print(f"Saved handoff #{snap['id']} for '{snap['project_slug']}' (via {source})")


def cmd_contract(args):
    db_path, _ = _db_and_mirror(args)
    contract = personal_os.build_task_contract(args.todo_id, db_path=db_path)
    yaml_text = contract["yaml"]
    if args.ai:
        refined = personal_os_llm.draft_task_contract(yaml_text, contract["todo"]["title"])
        yaml_text = refined["yaml"]
    print(yaml_text, end="")


def cmd_output(args):
    db_path, _ = _db_and_mirror(args)
    row = memory.add_pos_output(
        project_slug=personal_os.slugify(args.project),
        activity=args.activity,
        output=args.output,
        outcome=args.outcome,
        impact=args.impact,
        db_path=db_path,
    )
    print(f"Logged output #{row['id']} for '{row['project_slug']}'")


def cmd_review(args):
    db_path, _ = _db_and_mirror(args)
    ctx = personal_os.build_weekly_review_context(as_of=args.as_of, db_path=db_path)
    if args.ai:
        draft = personal_os_llm.draft_weekly_review(ctx)
        print(draft["markdown"], end="")
    else:
        print(ctx, end="")


def cmd_sync(args):
    db_path, mirror_dir = _db_and_mirror(args)
    res = personal_os.export_mirrors(mirror_dir=mirror_dir, db_path=db_path)
    print(f"Wrote {res['written']} mirror file(s) to {res['mirror_dir']}")


def build_parser():
    parser = argparse.ArgumentParser(description="Personal OS v1.0 CLI (Baymax/Rafiq)")
    parser.add_argument("--db", default="", help="Override SQLite DB path")
    parser.add_argument("--mirror-dir", default="", help="Override markdown mirror directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Show active projects, today's top 3, and due parked count")
    p_status.set_defaults(func=cmd_status)

    p_proj = sub.add_parser("project-add", help="Add or update a project (enforces max 3 active)")
    p_proj.add_argument("name")
    p_proj.add_argument("--slug", default="")
    p_proj.add_argument("--state", default="incubation", choices=personal_os.VALID_PROJECT_STATES)
    p_proj.add_argument("--lane", default="", choices=personal_os.VALID_LANES)
    p_proj.add_argument("--type", default="default", choices=personal_os.VALID_PROJECT_TYPES)
    p_proj.add_argument("--objective", default="")
    p_proj.add_argument("--milestone", default="")
    p_proj.add_argument("--repo", default="")
    p_proj.add_argument("--until", default="")
    p_proj.add_argument("--reason", default="")
    p_proj.add_argument("--swap-out", default="")
    p_proj.set_defaults(func=cmd_project_add)

    p_park = sub.add_parser("park", help="Park a project into incubation with an optional wake-up date")
    p_park.add_argument("slug")
    p_park.add_argument("--until", default="")
    p_park.add_argument("--reason", default="")
    p_park.set_defaults(func=cmd_park)

    p_cap = sub.add_parser("capture", help="Capture an idea into the inbox without disrupting active work")
    p_cap.add_argument("title")
    p_cap.add_argument("--problem", default="")
    p_cap.add_argument("--value", type=int, default=None)
    p_cap.add_argument("--project", default="")
    p_cap.add_argument("--until", default="")
    p_cap.add_argument("--reason", default="")
    p_cap.add_argument("--ai", action="store_true", help="Use local Ollama phi3 triage if available")
    p_cap.set_defaults(func=cmd_capture)

    p_due = sub.add_parser("due", help="List parked projects and ideas due for Sunday review")
    p_due.add_argument("--as-of", default="")
    p_due.set_defaults(func=cmd_due)

    p_ho = sub.add_parser("handoff", help="Save a project session handoff and update STATE.md")
    p_ho.add_argument("project")
    p_ho.add_argument("--notes", default="")
    p_ho.add_argument("--changed", default="")
    p_ho.add_argument("--state", default="")
    p_ho.add_argument("--blocker", default="")
    p_ho.add_argument("--next-action", default="")
    p_ho.add_argument("--files", default="")
    p_ho.add_argument("--resume-cost", default="low", choices=personal_os.VALID_RESUME_COSTS)
    p_ho.add_argument("--ai", action="store_true", help="Structure rough notes via local Ollama")
    p_ho.set_defaults(func=cmd_handoff)

    p_ct = sub.add_parser("contract", help="Print a YAML agent task contract for an open todo id")
    p_ct.add_argument("todo_id", type=int)
    p_ct.add_argument("--ai", action="store_true", help="Refine acceptance criteria via qwen2.5-coder")
    p_ct.set_defaults(func=cmd_contract)

    p_out = sub.add_parser("output", help="Log an Activity -> Output -> Outcome -> Impact entry")
    p_out.add_argument("project")
    p_out.add_argument("--activity", default="")
    p_out.add_argument("--output", default="")
    p_out.add_argument("--outcome", default="")
    p_out.add_argument("--impact", default="")
    p_out.set_defaults(func=cmd_output)

    p_rev = sub.add_parser("review", help="Print weekly review context (or draft via Ollama)")
    p_rev.add_argument("--as-of", default="")
    p_rev.add_argument("--ai", action="store_true", help="Draft markdown summary via llama3.1:8b")
    p_rev.set_defaults(func=cmd_review)

    p_sync = sub.add_parser("sync", help="Export one-way Markdown mirrors to companion/data/notes/personal_os/")
    p_sync.set_defaults(func=cmd_sync)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
