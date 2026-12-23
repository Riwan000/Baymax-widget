"""Rafiq Mission Control as a standalone desktop app.

Opens the dashboard in its own native window (own taskbar icon, no browser
chrome). Runs as a separate process from the always-on widget so the ~150 MB
Chromium engine is only in memory while the window is open.

    .venv\\Scripts\\pythonw.exe companion\\dashboard\\app_window.py

- Single instance: launching again just brings the existing window forward.
- If the widget daemon isn't running, the app starts the API server itself.
- Closing the window only closes the app; the daemon keeps collecting data.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Windows + QtWebEngine shows the window black during repaints and on
# show/restore - two known Chromium issues that compound here:
#   * gpu_compositing: the GPU-composited surface and the native window fight
#     over the same pixels, so a scroll or redraw presents an unpainted black
#     frame first. Disabling compositing (rasterisation still uses the GPU)
#     makes Chromium paint straight into the window surface.
#   * CalculateNativeWinOcclusion: Chromium treats the window as occluded and
#     throttles/blank its renderer, which surfaces as a black flash when the
#     window is raised or restored. It is being shown deliberately, so the
#     heuristic is wrong for this window.
# Both MUST be set before QtWebEngine initialises - which the imports below do
# - so this lives at module scope, not in main(). Only set when the user has not
# chosen their own flags, so a deliberate override still wins.
if sys.platform == "win32" and "QTWEBENGINE_CHROMIUM_FLAGS" not in os.environ:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        "--disable-gpu-compositing "
        "--disable-features=CalculateNativeWinOcclusion"
    )

from PySide6.QtCore import QLockFile, QProcess, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow

import status_store
from companion.dashboard.server import SOURCE_HASH, get_port
from companion.dashboard.icon import (
    MISSION_CONTROL_APP_ID,
    apply_window_taskbar_identity,
    ensure_icon,
    ensure_windows_shortcuts,
    make_rafiq_icon,
    make_rafiq_pixmap,
    set_process_app_id,
)

INSTANCE_KEY = "rafiq-mission-control"


def probe_server(port, timeout=0.6):
    """The ping body, or None if nothing is listening."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as r:
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def server_alive(port, timeout=0.6):
    return probe_server(port, timeout) is not None


def server_is_stale(port):
    """True when the daemon holding the port was started from older code.

    The widget daemon owns this port and normally outlives this window, so
    closing and reopening Mission Control does *not* pick up a server change.
    Without this check that combo silently half-works: the old daemon serves
    whatever HTML it started with while this window's newer UI fires requests
    at routes the process never registered.
    """
    info = probe_server(port)
    return bool(info) and info.get("source") != SOURCE_HASH


def ensure_server(port):
    """Uses the daemon's server if it's up, otherwise starts one in-process."""
    if server_alive(port):
        return
    from companion.dashboard.server import start_in_thread

    start_in_thread(port)
    for _ in range(40):
        if server_alive(port, timeout=0.3):
            return
        time.sleep(0.1)


OFFLINE_HTML = """<html><body style="background:#061a14;color:#7fbaa1;font-family:Segoe UI,sans-serif;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center"><h2 style="color:#f0fdf4;font-weight:600">Connecting to local service…</h2>
<p>Workspace Console API on port {port} is not reachable yet. Retrying automatically.</p></div></body></html>"""

# Shown instead of the dashboard when the daemon on the port is running older
# code than this window. Deliberately not auto-retried: only quitting the widget
# changes it, and a page that silently swaps itself out when that happens would
# hide the one action the user has to take.
STALE_HTML = """<html><body style="background:#061a14;color:#7fbaa1;font-family:Segoe UI,sans-serif;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center;max-width:520px"><h2 style="color:#f0fdf4;font-weight:600">Service restart required</h2>
<p style="line-height:1.5">The background service running on port {port} predates the current Workspace Console
build and lacks the required API endpoints.</p>
<p style="margin-top:20px"><a href="rafiq://restart" style="display:inline-block;padding:9px 18px;
background:#00a86b;color:#f0fdf4;font-weight:600;text-decoration:none;border-radius:6px">
Restart Service &amp; Reload</a></p>
<p style="line-height:1.5;font-size:13px;margin-top:16px">Alternatively, right-click the system tray icon → <b>Quit</b>,
then launch the monitor again.</p></div></body></html>"""


def restart_stale_daemon(port):
    """Terminates the stale widget daemon holding _widget.lock and launches a fresh one."""
    lock_path = status_store.STATUS_DIR / "_widget.lock"
    lock = QLockFile(str(lock_path))
    info = lock.getLockInfo()
    pid = info[0] if info and isinstance(info[0], int) else 0
    if pid > 0 and pid != os.getpid():
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=flags,
            timeout=5,
        )
        for _ in range(25):
            if not server_alive(port, timeout=0.2):
                break
            time.sleep(0.1)

    app_py = PROJECT_ROOT / "app.py"
    if app_py.exists():
        exe = sys.executable
        if sys.platform == "win32" and exe.lower().endswith("python.exe"):
            pythonw = Path(exe).with_name("pythonw.exe")
            if pythonw.exists():
                exe = str(pythonw)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen([exe, str(app_py)], cwd=str(PROJECT_ROOT), creationflags=flags)
        for _ in range(50):
            if server_alive(port, timeout=0.2):
                return True
            time.sleep(0.1)
    return server_alive(port, timeout=0.3)


def open_world_window():
    """Starts Rafiq World as its own process. It cannot be a view in here: 3D
    needs the GPU compositing this process turns off, and Chromium's flags
    apply to a whole process. A second click just raises the open window."""
    QProcess.startDetached(sys.executable, [str(Path(__file__).with_name("world_window.py"))])


class _MissionControlPage(QWebEnginePage):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        # "baymax" is the pre-rename scheme. It stays accepted because a page
        # already loaded by an older build can still post it, and a rejected
        # click would look like the restart button is broken.
        if url.scheme() in ("rafiq", "baymax") and url.host() == "restart":
            QTimer.singleShot(0, self._window.restart_daemon_and_reload)
            return False
        if url.scheme() == "rafiq" and url.host() == "world":
            QTimer.singleShot(0, open_world_window)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


class MissionControlWindow(QMainWindow):
    # What world_window.py changes for its own window.
    PAGE_PATH = "/"
    APP_ID = MISSION_CONTROL_APP_ID
    TITLE = "Workspace Console"
    SETTINGS_NAME = "MissionControl"
    SCRIPT_PATH = Path(__file__).resolve()

    def __init__(self, port, stale=False):
        super().__init__()
        self.port = port
        self.url = QUrl(f"http://127.0.0.1:{port}{self.PAGE_PATH}")
        self.setWindowTitle(self.TITLE)
        self.setMinimumSize(900, 600)

        self.view = QWebEngineView(self)
        self.view.setPage(_MissionControlPage(self, self.view))
        self.view.page().setBackgroundColor(Qt.black)
        self.view.titleChanged.connect(self.setWindowTitle)
        self.view.loadFinished.connect(self._on_load_finished)
        self.setCentralWidget(self.view)
        self.setStyleSheet("QMainWindow { background: #061a14; }")

        self._settings = QSettings("Rafiq", self.SETTINGS_NAME)
        geo = self._settings.value("geometry")
        if geo is None or not self.restoreGeometry(geo):
            self.resize(1280, 820)

        self._retry = QTimer(self)
        self._retry.setInterval(3000)
        self._retry.timeout.connect(self.view.reload)
        if stale:
            self.view.setHtml(STALE_HTML.format(port=port), self.url)
        else:
            self.view.load(self.url)

        apply_window_taskbar_identity(
            self,
            app_id=self.APP_ID,
            script_path=self.SCRIPT_PATH,
            display_name=self.TITLE,
        )

    def showEvent(self, event):
        super().showEvent(event)
        apply_window_taskbar_identity(
            self,
            app_id=self.APP_ID,
            script_path=self.SCRIPT_PATH,
            display_name=self.TITLE,
        )

    def restart_daemon_and_reload(self):
        self.view.setHtml(OFFLINE_HTML.format(port=self.port), self.url)
        QApplication.processEvents()
        restart_stale_daemon(self.port)
        self.view.load(self.url)

    def _on_load_finished(self, ok):
        if ok:
            self._retry.stop()
        else:
            self.view.setHtml(OFFLINE_HTML.format(port=self.port), self.url)
            self._retry.start()

    def bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self._settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(event)


def main(window_class=MissionControlWindow, instance_key=INSTANCE_KEY):
    # Own taskbar identity (otherwise Windows groups it under python.exe)
    set_process_app_id(window_class.APP_ID)

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName(window_class.TITLE)

    # Single instance: ask an existing window to come forward, then exit
    probe = QLocalSocket()
    probe.connectToServer(instance_key)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.waitForBytesWritten(300)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(instance_key)
    instance_server = QLocalServer()
    instance_server.listen(instance_key)

    try:
        app.setWindowIcon(make_rafiq_icon())
        ensure_windows_shortcuts()
    except Exception:
        app.setWindowIcon(QIcon(make_rafiq_pixmap()))

    port = get_port()
    ensure_server(port)

    window = window_class(port, stale=server_is_stale(port))
    instance_server.newConnection.connect(
        lambda: (instance_server.nextPendingConnection(), window.bring_to_front())
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
