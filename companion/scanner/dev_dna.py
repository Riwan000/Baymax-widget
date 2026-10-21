"""Scanner that detects developer languages, frameworks, and tools from project files.

Discovers libraries, linters, test frameworks, and languages without manual config.
"""

import json
from pathlib import Path
import re

from companion.brain import memory


KNOWN_FRAMEWORKS = {
    # Python
    "pyside6": ("framework", "PySide6"),
    "pyqt6": ("framework", "PyQt6"),
    "fastapi": ("framework", "FastAPI"),
    "flask": ("framework", "Flask"),
    "django": ("framework", "Django"),
    "pytest": ("tool", "pytest"),
    "torch": ("framework", "PyTorch"),
    "tensorflow": ("framework", "TensorFlow"),
    "langchain": ("framework", "LangChain"),
    "langgraph": ("framework", "LangGraph"),
    "ruff": ("tool", "ruff"),
    "black": ("tool", "black"),
    "uvicorn": ("tool", "Uvicorn"),
    # JS / TS
    "react": ("framework", "React"),
    "vue": ("framework", "Vue"),
    "next": ("framework", "Next.js"),
    "express": ("framework", "Express"),
    "tailwindcss": ("framework", "TailwindCSS"),
    "vitest": ("tool", "vitest"),
    "typescript": ("language", "TypeScript"),
    "eslint": ("tool", "ESLint"),
}


def scan_requirements_txt(file_path):
    """Parses requirements.txt for known packages."""
    discovered = []
    if not file_path.exists():
        return discovered

    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            # Extract package name before operators like >=, ==, <, etc.
            pkg_name = re.split(r"[><=~;]", line)[0].strip().lower()
            if pkg_name in KNOWN_FRAMEWORKS:
                cat, display_name = KNOWN_FRAMEWORKS[pkg_name]
                discovered.append((cat, display_name, "requirements.txt"))
            elif pkg_name:
                discovered.append(("framework", pkg_name, "requirements.txt"))
    except Exception:
        pass
    return discovered


def scan_package_json(file_path):
    """Parses package.json dependencies and devDependencies."""
    discovered = [("language", "JavaScript", "package.json")]
    if not file_path.exists():
        return discovered

    try:
        data = json.loads(file_path.read_text(encoding="utf-8", errors="ignore"))
        all_deps = {}
        all_deps.update(data.get("dependencies", {}))
        all_deps.update(data.get("devDependencies", {}))

        for dep in all_deps:
            dep_clean = dep.lower()
            if dep_clean in KNOWN_FRAMEWORKS:
                cat, display_name = KNOWN_FRAMEWORKS[dep_clean]
                discovered.append((cat, display_name, "package.json"))
            elif dep_clean.startswith("@types/") or dep_clean == "typescript":
                discovered.append(("language", "TypeScript", "package.json"))
    except Exception:
        pass
    return discovered


def scan_directory(project_dir):
    """Scans a project root directory and records all findings to developer_profile.db."""
    project_dir = Path(project_dir).resolve()
    memory.init_db()

    findings = []

    # Check Python indicators
    req_txt = project_dir / "requirements.txt"
    pyproject = project_dir / "pyproject.toml"
    has_py_files = bool(list(project_dir.glob("*.py")))

    if req_txt.exists() or pyproject.exists() or has_py_files:
        findings.append(("language", "Python", "project files"))

    if req_txt.exists():
        findings.extend(scan_requirements_txt(req_txt))

    # Check JS/TS indicators
    pkg_json = project_dir / "package.json"
    if pkg_json.exists():
        findings.extend(scan_package_json(pkg_json))

    # Record all findings in SQLite
    for cat, name, detected_from in findings:
        memory.record_dna_item(category=cat, name=name, detected_from=detected_from)

    return memory.get_dev_dna_profile()
