"""Discovers recently used Claude Code projects from the on-disk transcripts.

Stdlib-only and read-only. The widget only knows about *live* sessions (the
hook-written status files); a project whose session just ended vanishes from
the list even though `claude --continue` could resume it. Claude Code keeps one
folder per project under ``~/.claude/projects`` with a ``.jsonl`` transcript per
session, so the newest transcripts tell us what was worked on recently.

The folder name is the project path with every separator flattened to ``-``
(``C--Users-x-foo``), which is lossy: ``my-app`` and ``my\\app`` encode the
same. Decoding it was the first idea and is unreliable, so the real path is
read from the ``cwd`` field that Claude Code stamps on transcript lines.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 5
CACHE_TTL_SECONDS = 30.0  # the UI polls every 2s; transcripts change far slower
# Transcripts can be hundreds of MB. The first lines carry cwd, so read a small
# bounded head instead of the file - never the whole thing.
MAX_HEAD_BYTES = 64 * 1024
MAX_HEAD_LINES = 40
# Newest transcript in a folder may be a one-line stub with no cwd; fall back
# to a couple of older ones before giving the folder up.
MAX_TRANSCRIPTS_PER_FOLDER = 3

_cache_lock = threading.Lock()
_cache = {}  # key -> (computed_at, result)


def default_projects_dir():
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir) if config_dir else Path.home() / ".claude"
    return base / "projects"


def normalize_path(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def clear_cache():
    with _cache_lock:
        _cache.clear()


def _read_cwd(transcript):
    """Returns the first usable ``cwd`` in the head of one transcript, or None."""
    try:
        with open(transcript, "rb") as handle:
            head = handle.read(MAX_HEAD_BYTES)
    except OSError:
        return None
    for raw in head.split(b"\n")[:MAX_HEAD_LINES]:
        try:
            record = json.loads(raw)
        # RecursionError is not a ValueError: a pathologically nested line
        # ("[" * 50000) used to escape to the blanket handler in
        # discover_recent_projects and blank the whole Recent list.
        except (ValueError, RecursionError):  # malformed, or cut off by the byte cap
            continue
        cwd = record.get("cwd") if isinstance(record, dict) else None
        if isinstance(cwd, str) and cwd and os.path.isabs(cwd):
            return cwd
    return None


def _folder_transcripts(folder):
    """Top-level ``*.jsonl`` files in a project folder as (mtime, path), newest first."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.endswith(".jsonl"):
                    continue
                try:
                    if entry.is_file():
                        found.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    continue
    except OSError:
        return []
    found.sort(reverse=True)
    return found


def _scan_folders(projects_dir):
    """(newest_mtime, [transcripts newest-first]) per project folder, newest folder first."""
    folders = []
    try:
        with os.scandir(projects_dir) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                transcripts = _folder_transcripts(entry.path)
                if transcripts:
                    folders.append((transcripts[0][0], transcripts))
    except OSError:
        return []
    folders.sort(key=lambda item: item[0], reverse=True)
    return folders


def _compute(limit, projects_dir, excluded):
    results = []
    seen = set(excluded)
    for mtime, transcripts in _scan_folders(projects_dir):
        if len(results) >= limit:
            break
        for _, transcript in transcripts[:MAX_TRANSCRIPTS_PER_FOLDER]:
            try:
                cwd = _read_cwd(transcript)
                if cwd is None:
                    continue
                key = normalize_path(cwd)
                # Folders are visited newest first, so the first hit for a path
                # (e.g. the same project under two encodings) is the newest.
                if key in seen or not os.path.isdir(cwd):
                    break
                seen.add(key)
                results.append(
                    {
                        "path": os.path.normpath(cwd),
                        "name": os.path.basename(os.path.normpath(cwd)) or cwd,
                        "modified_at": mtime,
                        "session_file": transcript,
                    }
                )
                break
            except Exception:
                # One bad transcript must only skip itself, not the whole list.
                logger.debug("Skipping unreadable transcript %s", transcript, exc_info=True)
                continue
    return results


def discover_recent_projects(limit=DEFAULT_LIMIT, projects_dir=None, exclude_paths=()):
    """Recently used projects, newest first, as dicts with ``path``, ``name``,
    ``modified_at`` (epoch) and ``session_file``. Paths that no longer exist,
    and paths in ``exclude_paths`` (the cwds of live sessions - already shown
    above), are skipped. Never raises: any failure is logged at debug and
    yields ``[]``, since this is a nicety that must not break the widget."""
    try:
        directory = Path(projects_dir) if projects_dir is not None else default_projects_dir()
        excluded = frozenset(normalize_path(p) for p in exclude_paths if p)
        key = (str(directory), limit, excluded)
        now = time.monotonic()
        with _cache_lock:
            cached = _cache.get(key)
            if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
                return [dict(item) for item in cached[1]]
        result = _compute(limit, directory, excluded)
        with _cache_lock:
            # Drop stale keys (the exclude set changes as sessions come and
            # go) so the cache can't grow without bound.
            for stale in [k for k, v in _cache.items() if now - v[0] >= CACHE_TTL_SECONDS]:
                del _cache[stale]
            _cache[key] = (now, result)
        return [dict(item) for item in result]
    except Exception:
        logger.debug("Recent project discovery failed", exc_info=True)
        return []


def build_resume_command(path):
    """Returns (argv, popen_kwargs) that open a terminal in ``path`` running
    ``claude --continue``. Pure, so it can be tested without launching anything.

    ``path`` comes from a transcript on disk, so it is only ever passed as a
    list element or as ``cwd`` - never spliced into a command string or run
    through a shell. Windows Terminal is preferred, but it splits its own
    command line on ``;``, which is legal in a folder name; such a path (and
    any machine without wt) goes through a plain PowerShell console started
    with ``cwd=path`` instead, which has no such parsing. ``claude`` itself is
    resolved by PowerShell rather than by wt because an npm install provides
    only ``claude.cmd``, which wt's CreateProcess lookup would not find."""
    shell_args = ["powershell.exe", "-NoExit", "-Command", "claude", "--continue"]
    wt = shutil.which("wt")
    if wt and ";" not in path:
        return [wt, "-d", path] + shell_args, {}
    return shell_args, {
        "cwd": path,
        "creationflags": getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    }


def resume_project(path):
    """Opens a new terminal that resumes the most recent Claude Code session in
    ``path``. Returns True if a process was started."""
    if not isinstance(path, str) or not os.path.isdir(path):
        return False
    try:
        argv, kwargs = build_resume_command(path)
        subprocess.Popen(argv, **kwargs)
        return True
    except OSError:
        logger.warning("Could not launch Claude in %s", path, exc_info=True)
        return False
