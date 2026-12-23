"""Works out which project a folder belongs to, and where the harness keeps its state.

Read-only and stdlib-only. Personal OS and Rafiq World share it so a project
cannot be one thing in one view and something else in the other.

Git's own pointer files are read instead of running `git rev-parse`: World
resolves every known project on its first load, and one process per folder is
slow on Windows. tests/test_project_location.py compares the results with real
git (and, when ENGINEER_HARNESS_DIR is set, with the harness's own state_dir),
so this small port cannot drift unnoticed.
"""

import hashlib
from pathlib import Path
import re

HARNESS_MARKER = ".engineer-harness.json"
# These mirror engineer-harness/hooks/harness_state.py.
LOCAL_STATE_DIR_NAME = ".engineer-harness"
GIT_STATE_DIR_NAME = "engineer-harness"
NESTED_DIR_NAME = "nested"
KEY_HASH_CHARS = 10
KEY_SLUG_CHARS = 60


def _resolve(path):
    """Absolute path with its on-disk casing, or None.

    The casing matters: Personal OS stores lowercased paths, but the harness
    hashes a subfolder's name exactly as git reports it."""
    raw = str(path or "").strip()
    if not raw:
        return None
    try:
        return Path(raw).expanduser().resolve()
    except (OSError, ValueError, RuntimeError):
        return None


def _is_git_dir(path):
    # Same test git applies. A linked worktree's dir borrows objects and refs.
    return (path / "HEAD").is_file() and (
        (path / "commondir").is_file()
        or ((path / "objects").is_dir() and (path / "refs").is_dir())
    )


def _common_dir(git_dir):
    """The git dir shared by all worktrees. Only a linked worktree has a
    `commondir` file; a submodule also uses a `.git` file but owns its dir."""
    try:
        pointer = (git_dir / "commondir").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return git_dir
    return _resolve(git_dir / pointer) or git_dir


def _follow_git_file(entry):
    """The git dir a `.git` file points to, or None if the link is broken."""
    try:
        text = entry.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    if not text.startswith("gitdir:"):
        return None
    target = _resolve(entry.parent / text[len("gitdir:"):].strip())
    return target if target is not None and _is_git_dir(target) else None


def git_location(path):
    """(work tree top, common git dir) for a folder, or None outside git."""
    start = _resolve(path)
    if start is None:
        return None
    for folder in (start, *start.parents):
        entry = folder / ".git"
        if entry.is_file():
            # git gives up on a broken link (a pruned worktree) instead of
            # looking further up, so the harness treats it as not a repo.
            git_dir = _follow_git_file(entry)
            return (folder, _common_dir(git_dir)) if git_dir else None
        # But it ignores a `.git` folder that isn't a repository.
        if _is_git_dir(entry):
            return folder, _common_dir(entry)
    return None


def project_root(path):
    """The folder that stands for the whole project, or None for no path.

    The nearest harness marker wins, because the harness tracks subfolder
    projects separately and merging them would mix up their stages. Otherwise
    it is the repo, with linked worktrees folded into the main checkout: an
    agent working in a worktree is still working on that project."""
    start = _resolve(path)
    if start is None:
        return None
    location = git_location(start)
    top = location[0] if location else None

    base = None
    for folder in (start, *start.parents):
        if (folder / HARNESS_MARKER).is_file():
            base = folder
            break
        if folder == top:
            break
    if location is None:
        return base or start
    base = base or top

    common = location[1]
    # A submodule's common dir is .git/modules/<name>, and a bare repo has no
    # main checkout; both stay where they are.
    if common.name != ".git":
        return base
    candidate = common.parent / base.relative_to(top)
    # The folder may exist only on the worktree's branch.
    return candidate if candidate.is_dir() else base


def _nested_key(prefix):
    slug = re.sub(r"[^a-z0-9._-]+", "-", prefix.lower()).strip("-.")[:KEY_SLUG_CHARS] or "project"
    digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:KEY_HASH_CHARS]
    return f"{slug}-{digest}"


def harness_state_dir(path):
    """Where the harness stores this project's gate state, or None for no path."""
    root = _resolve(path)
    if root is None:
        return None
    location = git_location(root)
    if location is None:
        return root / LOCAL_STATE_DIR_NAME
    top, common = location
    base = common / GIT_STATE_DIR_NAME
    prefix = root.relative_to(top).as_posix()
    return base if prefix == "." else base / NESTED_DIR_NAME / _nested_key(prefix)
