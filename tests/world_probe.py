"""Opens the real World page on made-up projects and prints what happened as JSON.

Not collected by pytest, because it opens a window. Run it by hand to look at
the world or measure it:

    python tests/world_probe.py --projects 100 --seconds 5 --shot world.png
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from companion.dashboard import app_window  # noqa: E402 - sets the Chromium flags first

from PySide6.QtCore import QTimer, QUrl  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import uvicorn  # noqa: E402

from companion import personal_os, world_model, world_sources  # noqa: E402
from companion.dashboard.server import create_app  # noqa: E402

PORT = 8797
SETTLE_MS = 5000
STATES = ("running", "permission", "editing", "thinking", "idle", "stale", "done")
HOSTS = ("claude", "opencode", "antigravity", "cursor", "ollama", "other")
CREWS = (4, 1, 2, 5, 1, 3)
TYPES = personal_os.VALID_PROJECT_TYPES
NAMES = ("HireHoo", "widget", "restaurant_menu_optimiser", "Inferly", "openphysics", "code6", "Loadly")


def fake_world(count, live, stage=0):
    now = time.time()
    projects = []
    for i in range(count):
        state = STATES[i % len(STATES)] if i < live else "offline"
        # A few projects have several agents, one more than there is room for.
        crew = [] if state == "offline" else [
            {
                "id": f"s{i}-{n}", "host": HOSTS[(i + n) % len(HOSTS)], "model": "opus",
                "state": state if n == 0 else STATES[(i + n) % len(STATES)], "tool": "",
                "tokens": 0, "contextWindow": 84_000, "startedAt": now + n, "updatedAt": now,
                "canApprove": False, "canFocus": n == 0,
            }
            for n in range(CREWS[i % len(CREWS)])
        ]
        projects.append({
            "id": f"c:/code/project-{i}", "name": NAMES[i] if i < len(NAMES) else f"project-{i}",
            "type": TYPES[(i + i // len(TYPES)) % len(TYPES)], "typeSource": "manual",
            "stage": {**world_model.pick_stage(stage or i % 9 + 1, None), "source": "harness"},
            "tokens": {"lifetime": 4_321_000 // (i + 1), "today": 0, "approximate": True},
            "slot": i, "state": world_model._summary_state(crew), "lastUsedAt": now - i,
            "sessions": crew,
        })
    return {"generatedAt": now, "projects": projects}


class _Entry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", ctypes.c_long), ("flags", wintypes.DWORD),
        ("exe", ctypes.c_char * 260),
    ]


def family():
    """This process and Chromium's helpers, as process ids."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel.CreateToolhelp32Snapshot(2, 0))
    entry = _Entry(size=ctypes.sizeof(_Entry))
    parents = {}
    more = kernel.Process32First(snapshot, ctypes.byref(entry))
    while more:
        parents[entry.pid] = entry.parent
        more = kernel.Process32Next(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    pids = {os.getpid()}
    while True:
        found = {pid for pid, parent in parents.items() if parent in pids} - pids
        if not found:
            return pids
        pids |= found


def memory_megabytes():
    """(RAM of the family, graphics memory in use on the whole PC), or None.

    The whole PC, so compare it with a reading from before the window opened.
    Windows' per-process counter can't be used: it adds every frame Chromium
    hands to Qt and never takes one off, and shows gigabytes within seconds
    while the graphics cards' own totals don't move.
    """
    pids = ",".join(map(str, family()))
    script = (
        f"$ids = {pids}; $ram = (Get-Process -Id $ids -ErrorAction SilentlyContinue | Measure-Object PrivateMemorySize64 -Sum).Sum;"
        "$gpu = ((Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage','\\GPU Adapter Memory(*)\\Shared Usage'"
        " -ErrorAction SilentlyContinue).CounterSamples | Measure-Object CookedValue -Sum).Sum;"
        "\"$([int]($ram / 1MB)) $([int]($gpu / 1MB))\""
    )
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=20)
    try:
        ram, gpu = map(int, done.stdout.split())
    except ValueError:
        return None
    return ram, gpu


def cpu_seconds():
    """CPU time used so far by the family."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    total = 0
    for pid in family():
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        times = [wintypes.FILETIME() for _ in range(4)]
        if kernel.GetProcessTimes(wintypes.HANDLE(handle), *[ctypes.byref(t) for t in times]):
            total += sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7
        kernel.CloseHandle(wintypes.HANDLE(handle))
    return total


class _Page(QWebEnginePage):
    def __init__(self, parent):
        super().__init__(parent)
        self.messages = []

    def javaScriptConsoleMessage(self, level, message, line, source):
        self.messages.append(f"{level.name}: {message} ({source}:{line})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--projects", type=int, default=30)
    parser.add_argument("--live", type=int, default=6)
    parser.add_argument("--stage", type=int, default=0, help="put every project at this stage")
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--shot", default="")
    parser.add_argument("--size", default="1280x820", help="of the window, such as 1920x1040")
    parser.add_argument("--hour", type=float, help="show this time of day, such as 18.5")
    parser.add_argument("--port", type=int, default=PORT, help="another one lets several run at once")
    parser.add_argument("--script", default="", help="JavaScript to run before measuring")
    parser.add_argument("--celebrate", type=int, default=0, help="take the first projects to their next stage")
    parser.add_argument("--memory", action="store_true", help="also measure RAM and graphics memory")
    parser.add_argument("--real", action="store_true", help="show this PC's projects instead")
    args = parser.parse_args()

    # Never the real files: looking at the world must not rearrange it, or use
    # up a celebration the user has yet to see.
    state_dir = Path(tempfile.mkdtemp())
    world_sources.STATE_PATH = state_dir / "world_state.json"
    world_sources.SEEN_PATH = state_dir / "world_seen.json"
    if not args.real:
        model = fake_world(args.projects, args.live, args.stage)
        world_sources.get_world = lambda: model
    server = uvicorn.Server(uvicorn.Config(create_app(port=args.port), host="127.0.0.1", port=args.port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    unopened = memory_megabytes() if args.memory else None
    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    page = _Page(view)
    view.setPage(page)
    view.resize(*map(int, args.size.split("x")))
    view.load(QUrl(f"http://127.0.0.1:{args.port}{app_window.PAGE_PATHS['world']}"))
    view.show()
    view.activateWindow()
    result = {}

    def read(then):
        page.runJavaScript("window.rafiqWorldStats ? JSON.stringify(window.rafiqWorldStats()) : ''",
                           lambda text: then(json.loads(text) if text else {}))

    def begin():
        started = (cpu_seconds(), time.time())
        read(lambda first: QTimer.singleShot(int(args.seconds * 1000), lambda: read(
            lambda last: finish(first, last, started))))

    def finish(first, last, started):
        elapsed = time.time() - started[1]
        result.update(last)
        result["fps"] = round((last.get("frames", 0) - first.get("frames", 0)) / elapsed, 1)
        result["cpuPercent"] = round(100 * (cpu_seconds() - started[0]) / elapsed / os.cpu_count(), 2)
        result["console"] = page.messages
        if args.memory:
            now = memory_megabytes()
            if now and unopened:
                result["ramMB"], result["gpuMB"] = now[0], now[1] - unopened[1]
        if args.shot:
            view.grab().save(args.shot)
        app.quit()

    def settled():
        if args.hour is not None:
            page.runJavaScript(f"window.rafiqWorldHour = {args.hour}")
        if args.script:
            page.runJavaScript(args.script)
        for project in [] if args.real else model["projects"][:args.celebrate]:
            stage = min(9, project["stage"]["id"] + 1)
            project["stage"] = {**world_model.pick_stage(stage, None), "source": "harness"}
        QTimer.singleShot(2500 if args.script or args.hour is not None else 0, begin)

    QTimer.singleShot(SETTLE_MS, settled)
    QTimer.singleShot(45000, app.quit)
    app.exec()
    print(json.dumps(result))
    # Skips Chromium's slow teardown; nothing here needs saving.
    sys.stdout.flush()
    os._exit(0 if result else 1)


if __name__ == "__main__":
    main()
