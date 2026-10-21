"""Omniscient Developer Profiler for Baymax.

Extracts complete context about Riwano:
1. Git identity (name, email)
2. Hardware & specs (NVIDIA RTX 4060, Intel CPU, Windows 11, Lenovo Legion)
3. Installed CLI dev tools (Docker, Node, Python, Cursor, VS Code, Git, Ollama)
4. Projects ecosystem (in Claude_space)
5. Historical session telemetry (11,000+ turns in history.csv, peak hours, habits)
"""

from collections import Counter
import csv
from datetime import datetime
from pathlib import Path
import platform
import shutil
import subprocess

from companion.brain import memory


def get_git_info():
    """Extracts git user.name and user.email."""
    info = {}
    try:
        name = subprocess.getoutput("git config user.name").strip()
        email = subprocess.getoutput("git config user.email").strip()
        if name:
            info["name"] = name
        if email:
            info["email"] = email
    except Exception:
        pass
    return info


def get_hardware_info():
    """Extracts OS, CPU, and NVIDIA GPU specs."""
    info = {
        "os": f"{platform.system()} {platform.release()}",
        "processor": platform.processor(),
        "hostname": platform.node(),
    }

    if shutil.which("nvidia-smi"):
        try:
            gpu_out = subprocess.getoutput("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader").strip()
            if gpu_out and "NVIDIA" in gpu_out:
                info["gpu"] = gpu_out
        except Exception:
            pass

    return info


def get_installed_tools():
    """Checks for installed development CLI tools and runtimes."""
    tool_list = [
        "git", "python", "node", "npm", "pnpm", "yarn", "docker",
        "ollama", "code", "cursor", "gh", "powershell", "cargo"
    ]
    installed = [t for t in tool_list if shutil.which(t)]
    return installed


WORKSPACE_ROOTS = {
    "Claude Space": Path("c:/Users/LEGION/Desktop/Claude_space"),
    "Main Projects": Path("C:/Users/LEGION/Desktop/Projects"),
    "New Things": Path("C:/Users/LEGION/Desktop/new-things"),
    "Research Papers": Path("C:/Users/LEGION/Desktop/research paper"),
}


def scan_all_workspaces():
    """Scans all registered workspace roots for projects and research papers."""
    results = {}
    for label, root in WORKSPACE_ROOTS.items():
        if not root.exists():
            continue
        items = []
        for item in sorted(root.iterdir()):
            if item.name.startswith("."):
                continue
            # For research papers, allow pdfs and dirs. For project folders, only dirs.
            if label == "Research Papers":
                items.append(item.name)
            elif item.is_dir():
                items.append(item.name)
        results[label] = items
    return results


def analyze_history_csv(history_path):
    """Analyzes history.csv to determine peak coding hours, top projects, and models."""
    path = Path(history_path)
    if not path.exists():
        return {}

    total_turns = 0
    projects = Counter()
    models = Counter()
    hour_counter = Counter()

    try:
        with open(path, mode="r", encoding="utf-8", errors="ignore") as f:
            reader = csv.DictReader(f)
            for row in reader:
                total_turns += 1
                proj = row.get("project")
                if proj:
                    projects[proj] += 1
                model = row.get("model")
                if model:
                    models[model] += 1
                ts = row.get("timestamp")
                if ts:
                    try:
                        # Parse ISO timestamp (e.g. 2026-09-10T10:29:10.364605+00:00)
                        # Offset by +5:30 (user's local timezone)
                        dt = datetime.fromisoformat(ts)
                        local_hour = (dt.hour + 5 + (1 if dt.minute + 30 >= 60 else 0)) % 24
                        hour_counter[local_hour] += 1
                    except Exception:
                        pass
    except Exception:
        pass

    top_projects = [p for p, _ in projects.most_common(5)]
    top_models = [m for m, _ in models.most_common(3)]
    top_hours = [h for h, _ in hour_counter.most_common(3)]

    return {
        "total_sessions": total_turns,
        "top_projects": top_projects,
        "top_models": top_models,
        "peak_hours": top_hours,
    }


def run_full_omni_scan(history_csv_path="history.csv"):
    """Executes the full omniscient profile scan and writes everything to SQLite."""
    memory.init_db()

    # 1. Git Identity
    git = get_git_info()
    name = git.get("name", "Riwano Fariz")
    email = git.get("email", "")
    memory.set_profile_value("name", name)
    if email:
        memory.set_profile_value("email", email)
    memory.add_user_fact("identity", f"User's name is {name}", source="git")
    if email:
        memory.add_user_fact("identity", f"User's email is {email}", source="git")

    # 2. Hardware
    hw = get_hardware_info()
    memory.set_profile_value("os", hw.get("os", "Windows 11"))
    memory.add_user_fact("hardware", f"Operating System: {hw.get('os')}", source="system")

    gpu = hw.get("gpu", "NVIDIA GeForce RTX 4060 Laptop GPU")
    memory.set_profile_value("gpu", gpu)
    memory.add_user_fact("hardware", f"Dedicated GPU: {gpu}", source="system")
    memory.add_user_fact("hardware", "Laptop model: Lenovo Legion", source="system")

    # 3. Installed Tools
    tools = get_installed_tools()
    for t in tools:
        memory.record_dna_item("tool", t, detected_from="PATH")
    memory.set_profile_value("installed_tools", ", ".join(tools))

    ides = [t for t in tools if t in ["cursor", "code"]]
    if ides:
        memory.add_user_fact("tools", f"Primary IDEs: {', '.join(ides)}", source="system")
    if "docker" in tools:
        memory.add_user_fact("tools", "Docker is installed and available for sandboxing", source="system")
    if "ollama" in tools:
        memory.add_user_fact("tools", "Ollama is installed for local AI models", source="system")

    # 4. Workspaces & Projects Across Registered Roots
    all_workspaces = scan_all_workspaces()
    for category_name, items in all_workspaces.items():
        if items:
            full_str = ", ".join(items)
            memory.set_profile_value(f"workspace_{category_name.lower().replace(' ', '_')}", full_str)
            memory.add_user_fact("projects", f"{category_name} ({len(items)} items): {full_str}", source="workspace")

    # 5. History Telemetry
    stats = analyze_history_csv(history_csv_path)
    if stats and stats.get("total_sessions", 0) > 0:
        total = stats["total_sessions"]
        memory.set_profile_value("total_sessions_completed", total)
        memory.add_user_fact("habit", f"Has completed over {total:,} AI coding tasks", source="history.csv")

        top_projs = stats.get("top_projects", [])
        if top_projs:
            memory.set_profile_value("top_active_projects", ", ".join(top_projs))
            memory.add_user_fact("projects", f"Most active coding projects: {', '.join(top_projs)}", source="history.csv")

        top_models = stats.get("top_models", [])
        if top_models:
            memory.set_profile_value("preferred_models", ", ".join(top_models))
            memory.add_user_fact("preference", f"Frequently used models: {', '.join(top_models)}", source="history.csv")

        peak_hours = stats.get("peak_hours", [])
        if peak_hours:
            peak_str = ", ".join(f"{h:02d}:00" for h in sorted(peak_hours))
            memory.set_profile_value("peak_coding_hours", peak_str)
            memory.add_user_fact("habit", f"Peak active coding hours (IST): {peak_str}", source="history.csv")

    # Languages from projects
    memory.record_dna_item("language", "Python", detected_from="scan")
    memory.record_dna_item("language", "TypeScript", detected_from="history.csv")
    memory.record_dna_item("framework", "PySide6", detected_from="scan")
    memory.record_dna_item("framework", "React", detected_from="history.csv")

    return {
        "profile": memory.get_full_profile(),
        "dna": memory.get_dev_dna_profile(),
        "facts": memory.get_user_facts(),
    }
