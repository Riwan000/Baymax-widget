"""What the widget, its keeper, the hooks and the Console agree on: whether
Rafiq is switched off, who is running, and which code they are running.

Stdlib-only, like the hooks: keeper.py has to go on working while a
half-finished edit to the rest of the project can't even be imported."""

import hashlib
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time

WIDGET_DIR = Path(__file__).resolve().parent
STATUS_DIR = Path(os.environ.get("STATUS_DIR", Path.home() / ".claude" / "widget-status"))
APP_PATH = WIDGET_DIR / "app.py"
KEEPER_PATH = WIDGET_DIR / "keeper.py"

# Same opt-out the hooks honour: a test run must not put a Rafiq on the desktop.
NO_SPAWN_ENV = "WIDGET_NO_SPAWN"

WIDGET_LOCK_NAME = "_widget.lock"
KEEPER_LOCK_NAME = "_keeper.lock"
# The hooks look for this name too (they can't import this module).
OFF_NAME = "_off"
RUNNING_NAME = "_running.json"

# How a widget started with --takeover leaves when it didn't take over.
EXIT_BUSY = 3
EXIT_NO_ANSWER = 4

REPLACE_ATTEMPTS = 20

SOURCE_SUFFIXES = {".py", ".qss", ".html", ".js", ".css", ".png", ".webp", ".glb"}
SOURCE_FOLDERS = ("ui", "companion")
# Written while running, so counting them would restart the widget forever.
SKIPPED_FOLDERS = {"__pycache__", "data", "outputs"}
# Not part of the running widget. keeper.py watches itself and this module.
SKIPPED_FILES = {"install.py", "generate_screenshot.py", "keeper.py"}


def is_off():
    return (STATUS_DIR / OFF_NAME).exists()


def turn_off():
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    (STATUS_DIR / OFF_NAME).write_text("Rafiq is switched off in the Console.\n", encoding="utf-8")


def turn_on():
    (STATUS_DIR / OFF_NAME).unlink(missing_ok=True)
    ensure_keeper()


def read_json(name):
    try:
        data = json.loads((STATUS_DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(name, data):
    path = STATUS_DIR / name
    temporary = path.with_name(f"{name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            # Windows refuses while the other process is reading the old one.
            if attempt == REPLACE_ATTEMPTS - 1:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(0.01)


def widget_is_running():
    """Whether a live widget holds its lock. Asks Windows rather than looking up
    the pid in the file: after a crash that number soon belongs to some other
    python process, and the widget would be taken for running forever. Qt keeps
    the file open without sharing it for writing, so only a dead one's opens."""
    try:
        with open(STATUS_DIR / WIDGET_LOCK_NAME, "r+b"):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def lock_owner():
    """The pid written in the widget's lock, or None."""
    try:
        text = (STATUS_DIR / WIDGET_LOCK_NAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    pid = text.split("\n")[0].strip()
    return int(pid) if pid.isdigit() else None


def remove_released_lock():
    """Qt can't delete its lock file while someone is reading it. What stays
    behind names a process that is still alive, so nobody else could lock it."""
    for _ in range(REPLACE_ATTEMPTS):
        if widget_is_running():
            return
        try:
            (STATUS_DIR / WIDGET_LOCK_NAME).unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(0.01)


def running_widget():
    """What the running widget wrote about itself, or {} when nobody knows: a
    record left by an earlier one doesn't describe the lock's present owner."""
    record = read_json(RUNNING_NAME)
    return record if record and record.get("pid") == lock_owner() else {}


def acquire_keeper_lock():
    """The open file that holds the lock, or None if a keeper already has it.
    Windows drops the lock with the process, so a crash can't leave it behind."""
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        handle = open(STATUS_DIR / KEEPER_LOCK_NAME, "a+b")
    except OSError:
        return None
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def keeper_is_running():
    handle = acquire_keeper_lock()
    if handle is None:
        return True
    handle.close()
    return False


def pythonw():
    candidate = WIDGET_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if candidate.exists():
        return candidate
    candidate = Path(sys.executable).with_name("pythonw.exe")
    return candidate if candidate.exists() else Path(sys.executable)


def spawn(script, *args):
    return subprocess.Popen(
        [str(pythonw()), str(script), *args],
        cwd=str(WIDGET_DIR),
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )


def ensure_keeper():
    """Starts the keeper unless one is running or Rafiq is off. True if started."""
    if os.environ.get(NO_SPAWN_ENV) or is_off() or keeper_is_running():
        return False
    spawn(KEEPER_PATH)
    return True


def source_files():
    files = [p for p in WIDGET_DIR.glob("*.py") if p.name not in SKIPPED_FILES]
    files.append(WIDGET_DIR / "hooks" / "agent_usage.py")
    for folder in SOURCE_FOLDERS:
        for root, folders, names in os.walk(WIDGET_DIR / folder):
            folders[:] = [f for f in folders if f not in SKIPPED_FOLDERS]
            files.extend(Path(root) / n for n in names if Path(n).suffix in SOURCE_SUFFIXES)
    return sorted(p for p in files if not p.name.startswith("test_"))


def source_snapshot():
    """Cheap to take every second; differs whenever a file might have changed."""
    snapshot = []
    for path in source_files():
        try:
            info = path.stat()
        except OSError:
            continue
        snapshot.append((str(path), info.st_mtime_ns, info.st_size))
    return tuple(snapshot)


def source_stamp():
    """Identifies the code by content, so a checkout that only touches the
    files, or changes their line endings, is not an update."""
    digest = hashlib.sha1()
    for path in source_files():
        try:
            data = path.read_bytes().replace(b"\r\n", b"\n")
        except OSError:
            continue
        digest.update(f"\0{path.relative_to(WIDGET_DIR).as_posix()}\0{len(data)}\0".encode("utf-8"))
        digest.update(data)
    return digest.hexdigest()[:16]
