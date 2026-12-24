"""Opens a project's folder in Explorer or in a new terminal window.

Rafiq World's project card uses it. Callers pass a root the server worked out
itself, never text from a request. Folder names still come from whatever is on
disk, so they are treated as hostile: nothing is spliced into a command string,
no shell parses one, and nothing is looked up by a bare name. Windows searches
the current directory for those, so a project holding its own powershell.exe
would have it run. That bare-name lookup is why recent_projects'
build_resume_command isn't reused here.
"""

import ctypes
import logging
import os
from pathlib import Path
import re
import subprocess

logger = logging.getLogger(__name__)

# A folder on a lettered drive. Leaves out UNC shares, where merely looking
# sends the user's Windows login to the server, device paths, and drive roots.
_LOCAL_FOLDER = re.compile(r"[A-Za-z]:\\[^\\]")
# Windows Terminal splits its command line on ";" and expands %NAME% in the
# starting directory. Both are legal in folder names, even inside quotes.
_WT_SPECIAL = frozenset(";%")
_MAX_PATH_CHARS = 32768


def _system_directory():
    """Asked from Windows: %SystemRoot% is only as good as our environment."""
    buffer = ctypes.create_unicode_buffer(_MAX_PATH_CHARS)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(buffer, _MAX_PATH_CHARS):
        raise OSError("Windows did not report its system directory")
    return buffer.value


def _powershell():
    return os.path.join(_system_directory(), "WindowsPowerShell", "v1.0", "powershell.exe")


def _windows_terminal():
    """Its per-user alias, or None. shutil.which would look in the current
    directory before PATH."""
    local = os.environ.get("LOCALAPPDATA") or ""
    if not os.path.isabs(local):
        return None
    alias = os.path.join(local, "Microsoft", "WindowsApps", "wt.exe")
    # The alias is a special reparse point that not every Python can follow.
    return alias if os.path.lexists(alias) else None


def is_openable(root):
    """True for an existing folder on a lettered drive."""
    path = str(root)
    # The pattern goes first, so a network path is never touched.
    if not _LOCAL_FOLDER.match(path):
        return False
    try:
        return Path(path).is_dir()
    except (OSError, ValueError):
        return False


def open_folder(root):
    """Shows the folder in Explorer. Returns True if Windows accepted it."""
    if not is_openable(root):
        return False
    try:
        # Given "app", Windows may run a neighbouring app.exe instead. The
        # trailing backslash rules that out, and only folders can be explored,
        # so no file can start this way. explorer.exe's own command line is
        # avoided because it splits on commas.
        os.startfile(str(root) + "\\", "explore")
        return True
    except (OSError, ValueError):
        logger.warning("Could not open the folder %s", root, exc_info=True)
        return False


def _terminal_commands(path):
    """(argv, Popen options) to try, best first."""
    commands = []
    terminal = _windows_terminal()
    if terminal and not _WT_SPECIAL.intersection(path):
        # Started from the system directory, not the project: a terminal
        # profile may name its shell without a path.
        commands.append((
            [terminal, "-w", "new", "new-tab", "-d", path], {"cwd": _system_directory()}
        ))
    commands.append((
        [_powershell(), "-NoExit"],
        {"cwd": path, "creationflags": subprocess.CREATE_NEW_CONSOLE},
    ))
    return commands


def open_terminal(root):
    """Opens a new terminal window in the folder. Returns True if it started."""
    if not is_openable(root):
        return False
    try:
        commands = _terminal_commands(str(root))
    except OSError:
        logger.warning("Could not prepare a terminal for %s", root, exc_info=True)
        return False
    for argv, options in commands:
        try:
            subprocess.Popen(argv, **options)
            return True
        except (OSError, ValueError):
            # The alias outlives an uninstalled Windows Terminal, so try the next.
            logger.warning("Could not start %s in %s", argv[0], root, exc_info=True)
    return False
