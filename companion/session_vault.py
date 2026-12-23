"""Writes session-summary notes into the user's Obsidian vault.

One markdown file per burst with a name derived only from the burst itself
(project, first-activity time, session id), so a retry after a crash
overwrites the same file instead of leaving a duplicate beside it.
"""

from datetime import datetime
import glob
import json
import os
from pathlib import Path
import re

from companion.brain import note_sources

_FILENAME_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
MAX_COMPONENT_CHARS = 60
SESSION_ID_CHARS = 8


def safe_component(text, fallback="Unknown"):
    """A single Windows-safe file/folder name from arbitrary text."""
    cleaned = _FILENAME_UNSAFE.sub("", str(text or "")).strip(" .")[:MAX_COMPONENT_CHARS].strip(" .")
    if not cleaned or cleaned.lower().split(".")[0] in _WINDOWS_RESERVED:
        return fallback
    return cleaned


def resolve_vault(cfg, appdata=None):
    """The vault to write into, or None (then only SQLite gets the summary).

    A configured path wins. Otherwise Obsidian's registry is used, but only when
    it lists exactly one vault: with several there is no way to know which one
    the person wants session notes in, and guessing would scatter them.
    """
    configured = note_sources.session_summary_settings(cfg)["obsidian_vault"]
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_dir() else None
    appdata_dir = appdata if appdata is not None else os.environ.get("APPDATA", "")
    if not appdata_dir:
        return None
    vaults = note_sources.obsidian_vault_paths(appdata_dir)
    return vaults[0] if len(vaults) == 1 else None


def note_path(vault, cfg, project, start_time, session_id):
    """<vault>/<folder>/<project>/<YYYY-MM-DD> <HHMM> <sid8>.md

    The file name depends only on the burst's first timestamp and the session id.
    The project folder is derived from the data and can differ between a failed
    attempt and its retry (more lines arrived, a repo got a .git), so an
    existing note with the same name in ANY project folder is reused rather than
    leaving a twin beside it.
    """
    root = note_sources.summaries_dir(vault, cfg)
    sid = safe_component(str(session_id)[:SESSION_ID_CHARS], fallback="session")
    name = f"{start_time:%Y-%m-%d} {start_time:%H%M} {sid}.md"
    for existing in sorted(root.glob(f"*/{glob.escape(name)}")):
        return existing
    return root / safe_component(project) / name


def render_note(title, body, tool, project, session_id, start_time):
    # json.dumps gives a valid YAML double-quoted scalar, so a project or title
    # containing ':' or '"' cannot break out of the frontmatter.
    return (
        "---\n"
        f"date: {start_time:%Y-%m-%d}\n"
        f"time: \"{start_time:%H:%M}\"\n"
        f"tool: {json.dumps(tool)}\n"
        f"project: {json.dumps(project)}\n"
        f"session: {json.dumps(str(session_id))}\n"
        "tags: [session-summary]\n"
        "---\n\n"
        f"# {title}\n\n"
        f"{body.strip()}\n"
    )


def _is_inside(root, path):
    root_real = os.path.normcase(os.path.realpath(root))
    path_real = os.path.normcase(os.path.realpath(path))
    try:
        return os.path.commonpath([root_real, path_real]) == root_real
    except ValueError:  # different drives
        return False


def write_note(vault, path, text):
    """Atomically writes text to path, refusing anything outside the vault.

    The containment check runs BEFORE any folder is created, so a refused path
    leaves nothing behind."""
    target = Path(path)
    if not _is_inside(vault, target.parent):
        raise ValueError(f"refusing to write outside the vault: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Same-folder temp file + os.replace: Obsidian's file watcher and a cloud
    # sync client never see a half-written note.
    temp = target.with_name(f".{target.name}.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temp, target)
    return target


def local_time(epoch):
    """Burst start as a local naive datetime (what the user sees on their clock).

    Deliberately no wall-clock fallback: this feeds the note's file name, which
    must be identical on a retry."""
    return datetime.fromtimestamp(epoch)
