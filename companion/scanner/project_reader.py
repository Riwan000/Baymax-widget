"""Deep Project Reader for Baymax.

Scans any directory/repo (full path, relative path, or project name in Claude_space)
and extracts:
- Project purpose & summary (from README.md / package.json)
- Tech stack (dependencies, languages, frameworks)
- Directory layout & entry points
- Git branch & recent commit history
Stores findings in developer_profile.db so Baymax remembers what each project does.
"""

import json
from pathlib import Path
import re
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from companion.brain import memory
from companion.scanner import dev_dna


WORKSPACE_ROOTS = [
    Path("c:/Users/LEGION/Desktop/Claude_space"),
    Path("C:/Users/LEGION/Desktop/Projects"),
    Path("C:/Users/LEGION/Desktop/new-things"),
    Path("C:/Users/LEGION/Desktop/research paper"),
]


ROOT_ALIASES = {
    "projects": Path("C:/Users/LEGION/Desktop/Projects"),
    "project": Path("C:/Users/LEGION/Desktop/Projects"),
    "new-things": Path("C:/Users/LEGION/Desktop/new-things"),
    "new things": Path("C:/Users/LEGION/Desktop/new-things"),
    "research paper": Path("C:/Users/LEGION/Desktop/research paper"),
    "research papers": Path("C:/Users/LEGION/Desktop/research paper"),
    "papers": Path("C:/Users/LEGION/Desktop/research paper"),
    "claude space": Path("c:/Users/LEGION/Desktop/Claude_space"),
    "claude_space": Path("c:/Users/LEGION/Desktop/Claude_space"),
}


def clean_target_query(raw_target):
    """Strips conversational fillers like 'the ... folder and check again'."""
    text = str(raw_target).strip().strip('"').strip("'")
    text = re.sub(r"\b(and\s+(check|see|let\s+me\s+know|tell\s+me)(\s+again)?)\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(the|folder|directory|workspace|my)\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def resolve_project_path(target):
    """Resolves target into an absolute Path object.
    Supports full path, relative path, root aliases, or folder name in any registered workspace root."""
    target_clean = clean_target_query(target)

    # Check root aliases first
    target_lower = target_clean.lower()
    if target_lower in ROOT_ALIASES:
        return ROOT_ALIASES[target_lower].resolve()

    p = Path(target_clean)
    if p.exists() and p.is_dir():
        return p.resolve()

    # Check raw target as path directly
    raw_p = Path(str(target).strip().strip('"').strip("'"))
    if raw_p.exists() and raw_p.is_dir():
        return raw_p.resolve()

    # Check across all workspace roots
    for root in WORKSPACE_ROOTS:
        candidate = root / target_clean
        if candidate.exists() and candidate.is_dir():
            return candidate.resolve()

    # Check relative to cwd
    cwd_path = Path.cwd() / target_clean
    if cwd_path.exists() and cwd_path.is_dir():
        return cwd_path.resolve()

    return None


def read_readme_summary(project_dir, max_lines=25):
    """Reads top summary lines from README.md if present."""
    for name in ["README.md", "readme.md", "README", "ReadMe.md"]:
        f = project_dir / name
        if f.exists():
            try:
                lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
                # Filter out pure badge lines and empty headers
                clean_lines = []
                for line in lines:
                    stripped = line.strip()
                    if stripped.startswith("[![") or stripped.startswith("!["):
                        continue
                    if stripped:
                        clean_lines.append(stripped)
                    if len(clean_lines) >= max_lines:
                        break
                return "\n".join(clean_lines[:15])
            except Exception:
                pass
    return None


def inspect_git_status(project_dir):
    """Extracts git branch and last commit message if git repo."""
    git_dir = project_dir / ".git"
    if not git_dir.exists():
        return None

    try:
        branch = subprocess.getoutput(f'git -C "{project_dir}" branch --show-current').strip()
        last_commit = subprocess.getoutput(f'git -C "{project_dir}" log -1 --pretty=format:"%s (%ar)"').strip()
        return {"branch": branch, "last_commit": last_commit}
    except Exception:
        return None


def inspect_tree_layout(project_dir, max_depth=2):
    """Collects top-level structure and primary entry points."""
    layout = {"folders": [], "key_files": []}
    key_file_patterns = [
        "main.py", "app.py", "index.ts", "index.js", "App.tsx",
        "server.py", "server.ts", "Dockerfile", "docker-compose.yml"
    ]

    try:
        for item in sorted(project_dir.iterdir()):
            if item.name.startswith(".") or item.name == "node_modules" or item.name == "__pycache__":
                continue
            if item.is_dir():
                layout["folders"].append(item.name)
            elif item.is_file():
                if item.name in key_file_patterns:
                    layout["key_files"].append(item.name)
    except Exception:
        pass
    return layout


def read_project(target_path):
    """Reads and parses an entire project directory, logging all details to SQLite."""
    project_dir = resolve_project_path(target_path)
    if not project_dir:
        return {"error": f"Could not find project directory: '{target_path}'"}

    project_name = project_dir.name
    memory.init_db()

    # Check if this is a root collection directory (e.g. Desktop\Projects)
    is_root = any(project_dir.resolve() == r.resolve() for r in WORKSPACE_ROOTS) or project_name.lower() in ["projects", "new-things", "research paper", "claude_space"]
    if is_root:
        sub_items = [d.name for d in sorted(project_dir.iterdir()) if not d.name.startswith(".")]
        summary_fact = f"Workspace root '{project_name}' contains {len(sub_items)} items: {', '.join(sub_items[:20])}."
        memory.add_user_fact("projects", summary_fact, source=f"scan:{project_name}")
        memory.set_profile_value(f"workspace_{project_name.lower()}", ", ".join(sub_items))
        return {
            "name": project_name,
            "is_root": True,
            "path": str(project_dir),
            "languages": ["Multiple"],
            "frameworks": [],
            "tools": [],
            "items": sub_items,
            "layout": {"folders": sub_items, "key_files": []},
            "fact_logged": summary_fact,
        }

    # 1. Framework & language scan
    dna_profile = dev_dna.scan_directory(project_dir)

    # 2. README summary
    readme = read_readme_summary(project_dir)

    # 3. Git details
    git_info = inspect_git_status(project_dir)

    # 4. Directory layout
    layout = inspect_tree_layout(project_dir)

    # Formulate structured summary
    languages = dna_profile.get("languages", [])
    frameworks = dna_profile.get("frameworks", [])

    summary_fact = (
        f"Project '{project_name}' located at {project_dir}. "
        f"Tech stack: {', '.join(languages + frameworks) or 'General'}. "
    )
    if readme:
        first_line = readme.splitlines()[0].strip("# ")
        summary_fact += f"Overview: {first_line[:120]}."

    # Save to SQLite
    memory.add_user_fact("project", summary_fact, source=f"scan:{project_name}")
    memory.set_profile_value(f"project_{project_name}_path", str(project_dir))

    return {
        "name": project_name,
        "path": str(project_dir),
        "languages": languages,
        "frameworks": frameworks,
        "tools": dna_profile.get("tools", []),
        "readme_summary": readme,
        "git": git_info,
        "layout": layout,
        "fact_logged": summary_fact,
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python project_reader.py <path_or_project_name>")
        print("Examples:")
        print("  python project_reader.py widget")
        print("  python project_reader.py c:/Users/LEGION/Desktop/Claude_space/career-ops")
        sys.exit(1)

    target = sys.argv[1]
    res = read_project(target)
    if "error" in res:
        print(f"Error: {res['error']}")
        sys.exit(1)

    print("=" * 60)
    print(f" BAYMAX PROJECT SCAN: {res['name']}")
    print("=" * 60)
    print(f"Path       : {res['path']}")
    print(f"Languages  : {', '.join(res['languages']) or 'None'}")
    print(f"Frameworks : {', '.join(res['frameworks']) or 'None'}")
    print(f"Key Folders: {', '.join(res['layout']['folders'])}")
    print(f"Key Files  : {', '.join(res['layout']['key_files'])}")
    if res.get("git"):
        print(f"Git Branch : {res['git']['branch']} (Last: {res['git']['last_commit']})")
    if res.get("readme_summary"):
        print("\nREADME Preview:")
        print("-" * 40)
        print(res["readme_summary"])
    print("=" * 60)
    print(f"\n[Saved to Baymax's SQLite Memory Database]")


if __name__ == "__main__":
    main()
