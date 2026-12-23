"""Auto-discovered note sources and recency helpers for Rafiq's knowledge hub.

Rafiq's own notes table stayed empty because the only way in was typing
`/note`, while the developer's real knowledge was already sitting on disk in
three tools. Discovering them here means it gets searched with no extra setup:

- Obsidian vaults, read from Obsidian's own vault registry
- Claude Code memory files (~/.claude/projects/<project>/memory/*.md)
- Google Antigravity conversation artifacts (implementation plans,
  walkthroughs, tasks) in ~/.gemini/antigravity/brain/<conversation>/*.md

Each source can be switched off in config.json:
    "knowledge_sources": {"obsidian": false, "claude_memory": true, "antigravity": true}
"""

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import time

from companion import config as user_config

# Antigravity keeps scraped pages of 1MB+ beside its plans. Keyword-scoring a
# blob that size swamps real notes and costs a full read per cache miss.
MAX_NOTE_FILE_BYTES = 512 * 1024

SOURCE_OBSIDIAN = "obsidian"
SOURCE_CLAUDE_MEMORY = "claude_memory"
SOURCE_ANTIGRAVITY = "antigravity"

# Antigravity's brain folders hold ~30k .txt logs and scratch files next to the
# few hundred .md artifacts worth reading, so its sources are .md-only and stop
# one level down (brain/<conversation>/plan.md). Deeper .md files are scratch.
_MD_ONLY = (".md",)
_OBSIDIAN_MAX_DEPTH = 4
_ANTIGRAVITY_MAX_DEPTH = 1

# Claude's MEMORY.md is an index of one-line pointers to the other memory
# files; indexing it would duplicate every hit with a weaker snippet.
_CLAUDE_MEMORY_SKIP = frozenset({"memory.md"})

# Session-summary defaults live here (not in the learner) because the scanner
# needs the folder name to exclude it and must not import the learner.
DEFAULT_IDLE_MINUTES = 20
DEFAULT_SESSION_TOOLS = ("claude", "antigravity")
DEFAULT_SUMMARY_FOLDER = "Rafiq Sessions"

SECONDS_PER_DAY = 86400.0
# (max age in days, score bonus). The bonus only reorders notes that already
# matched a keyword, so an old note still wins when it is the only match.
_RECENCY_TIERS = ((7, 3), (30, 2), (90, 1))
_MAX_FUTURE_SKEW_DAYS = 1
_MS_EPOCH_THRESHOLD = 1e11  # epoch seconds stay below this until the year 5138


def make_source(
    path, label, max_depth, extensions=(".md", ".txt"), skip_names=frozenset(), dedicated=True,
    skip_dirs=frozenset(),
):
    """Builds the root description the markdown scanner walks.

    skip_dirs holds absolute directory paths the scanner must not enter. The
    session-summary folder goes here: those notes are already in developer_notes,
    so scanning them from the vault too would return every summary twice.
    """
    return {
        "path": Path(path),
        "label": label,
        "dedicated": dedicated,
        "max_depth": max_depth,
        "extensions": tuple(extensions),
        "skip_names": frozenset(skip_names),
        "skip_dirs": normalize_dirs(skip_dirs),
    }


def normalize_dirs(paths):
    """Case-folded absolute form so Windows spellings of one folder compare equal."""
    return frozenset(os.path.normcase(os.path.abspath(str(p))) for p in paths)


def _source_enabled(cfg, name):
    toggles = cfg.get("knowledge_sources")
    if not isinstance(toggles, dict):
        return True
    return toggles.get(name, True) is not False


def obsidian_vault_paths(appdata):
    """Existing vault folders registered in Obsidian's own obsidian.json."""
    registry = Path(appdata) / "obsidian" / "obsidian.json"
    try:
        registry_data = json.loads(registry.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    # A hand-edited or future-format registry must not take down every notes
    # caller (chat, dashboard, Telegram), so anything unexpected is skipped.
    vaults = registry_data.get("vaults") if isinstance(registry_data, dict) else None
    if not isinstance(vaults, dict):
        return []
    paths = []
    for vault in vaults.values():
        raw_path = vault.get("path") if isinstance(vault, dict) else None
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        vault_path = Path(raw_path)
        if vault_path.is_dir():
            paths.append(vault_path)
    return paths


def session_summary_settings(cfg):
    """The "session_summaries" config block with defaults filled in."""
    raw = cfg.get("session_summaries")
    raw = raw if isinstance(raw, dict) else {}
    try:
        idle_minutes = max(1.0, float(raw.get("idle_minutes", DEFAULT_IDLE_MINUTES)))
    except (TypeError, ValueError):
        idle_minutes = float(DEFAULT_IDLE_MINUTES)
    tools = raw.get("tools")
    if not isinstance(tools, (list, tuple)):
        tools = DEFAULT_SESSION_TOOLS
    return {
        "enabled": raw.get("enabled", True) is not False,
        "idle_minutes": idle_minutes,
        "tools": tuple(str(t).lower() for t in tools),
        "model": str(raw.get("model") or "").strip(),
        "obsidian_vault": str(raw.get("obsidian_vault") or "").strip(),
        "obsidian_folder": str(raw.get("obsidian_folder") or "").strip() or DEFAULT_SUMMARY_FOLDER,
    }


_FOLDER_UNSAFE = re.compile(r'[<>:"|?*\x00-\x1f]')


def summary_folder_parts(folder):
    """Splits the configured folder into safe path components.

    The value comes from a hand-edited config; '..' or an absolute path must not
    be able to point the writer (or the scanner exclusion) outside the vault.
    """
    parts = []
    for raw in re.split(r"[\\/]+", str(folder)):
        part = _FOLDER_UNSAFE.sub("", raw).strip(" .")
        if part:
            parts.append(part)
    return parts or [DEFAULT_SUMMARY_FOLDER]


def summaries_dir(vault_path, cfg):
    """<vault>/<configured folder> where session summaries are written."""
    settings = session_summary_settings(cfg)
    return Path(vault_path).joinpath(*summary_folder_parts(settings["obsidian_folder"]))


def summary_dirs_resolved(config_path=None, appdata=None):
    """Every session-summary folder, as normalized absolute AND real paths.

    The scanner excludes these for ALL sources, not just the discovered Obsidian
    one: the same vault is also reachable through notes_dirs, RAFIQ_NOTES_DIRS,
    a workspace root that contains it, or a configured obsidian_vault that is a
    subfolder of a registered vault. Those notes are already in developer_notes
    and would otherwise be returned twice.
    """
    cfg = user_config.load_raw_config(config_path)
    appdata_dir = appdata if appdata is not None else os.environ.get("APPDATA", "")
    vaults = obsidian_vault_paths(appdata_dir) if appdata_dir else []
    configured = session_summary_settings(cfg)["obsidian_vault"]
    if configured and Path(configured).expanduser().is_dir():
        vaults.append(Path(configured).expanduser())
    found = set()
    for vault in vaults:
        folder = summaries_dir(vault, cfg)
        found.add(os.path.normcase(os.path.abspath(str(folder))))
        found.add(os.path.normcase(os.path.realpath(str(folder))))
    return frozenset(found)


def is_under_any(path, dirs):
    """True when path equals or sits inside one of the normalized dirs."""
    if not dirs:
        return False
    candidates = {os.path.normcase(os.path.abspath(str(path))), os.path.normcase(os.path.realpath(str(path)))}
    return any(c == d or c.startswith(d + os.sep) for c in candidates for d in dirs)


def _obsidian_sources(appdata, cfg):
    return [
        make_source(
            vault, "Obsidian", _OBSIDIAN_MAX_DEPTH, _MD_ONLY,
            skip_dirs=[summaries_dir(vault, cfg)],
        )
        for vault in obsidian_vault_paths(appdata)
    ]


def _claude_project_label(slug):
    """'C--Users-me-Desktop-Claude-space-widget' -> 'widget'.

    The slug replaces every path separator with '-', so the original path is
    ambiguous; the last segment is the readable part users recognize.
    """
    tail = slug.rstrip("-").rsplit("-", 1)[-1]
    return tail or slug


def _claude_memory_sources(home):
    projects = Path(home) / ".claude" / "projects"
    try:
        project_dirs = sorted(p for p in projects.iterdir() if p.is_dir())
    except OSError:
        return []
    sources = []
    for project in project_dirs:
        mem_dir = project / "memory"
        if mem_dir.is_dir():
            label = f"Claude memory ({_claude_project_label(project.name)})"
            sources.append(make_source(mem_dir, label, 0, _MD_ONLY, _CLAUDE_MEMORY_SKIP))
    return sources


def _antigravity_sources(home):
    brain = Path(home) / ".gemini" / "antigravity" / "brain"
    if not brain.is_dir():
        return []
    return [make_source(brain, "Antigravity", _ANTIGRAVITY_MAX_DEPTH, _MD_ONLY)]


def discover_note_sources(config_path=None, home=None, appdata=None):
    """Returns scanner roots for every enabled note tool found on this PC."""
    cfg = user_config.load_raw_config(config_path)
    home_dir = Path(home) if home is not None else Path.home()
    appdata_dir = appdata if appdata is not None else os.environ.get("APPDATA", "")

    sources = []
    if appdata_dir and _source_enabled(cfg, SOURCE_OBSIDIAN):
        sources.extend(_obsidian_sources(appdata_dir, cfg))
    if _source_enabled(cfg, SOURCE_CLAUDE_MEMORY):
        sources.extend(_claude_memory_sources(home_dir))
    if _source_enabled(cfg, SOURCE_ANTIGRAVITY):
        sources.extend(_antigravity_sources(home_dir))
    return sources


# =============================================================================
# Recency
# =============================================================================

def to_epoch(value):
    """Normalizes the timestamp shapes the sources use into epoch seconds.

    Excalidraw stores epoch milliseconds, file mtimes are epoch seconds, SQLite's
    CURRENT_TIMESTAMP is a naive 'YYYY-MM-DD HH:MM:SS' in UTC, and Notion sends
    ISO 8601 with a trailing 'Z'. Returns None for anything unparseable.
    """
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        if not math.isfinite(num) or num <= 0:
            return None
        return num / 1000.0 if num > _MS_EPOCH_THRESHOLD else num
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def recency_bonus(value, now=None):
    """Score bonus for recently written notes, so stale entries fade."""
    ts = to_epoch(value)
    if ts is None:
        return 0
    age_days = ((now if now is not None else time.time()) - ts) / SECONDS_PER_DAY
    # A date far in the future is corrupt, not "very recent"; a small negative
    # age is just clock skew between machines and still counts as fresh.
    if age_days < -_MAX_FUTURE_SKEW_DAYS:
        return 0
    for max_days, bonus in _RECENCY_TIERS:
        if age_days <= max_days:
            return bonus
    return 0


def format_day(value):
    """'YYYY-MM-DD' (local time) for display in Rafiq's context, or ''."""
    ts = to_epoch(value)
    if ts is None:
        return ""
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        # One corrupt Excalidraw element (e.g. updated=1e20) must not drop the
        # whole knowledge block, which persona.py would silently swallow.
        return ""
