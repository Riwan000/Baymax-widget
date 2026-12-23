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

# CalculateNativeWinOcclusion: Chromium treats the window as occluded and
# throttles/blanks its renderer, which surfaces as a black flash when the window
# is raised or restored. It is being shown deliberately, so the heuristic is
# wrong for this window.
#
# --disable-gpu-compositing used to be here too, against black flashes while
# maximising. It covers the whole process, and Rafiq World, which is in this
# window, falls from 30 fps to about 5 with it. NIGHT, under every page, is what
# keeps those moments from being black now. Only the first maximise of a run
# can still flash, for up to a third of a second.
#
# MUST be set before QtWebEngine initialises - which the imports below do - so
# this lives at module scope, not in main(). Only set when the user has not
# chosen their own flags, so a deliberate override still wins. The old default
# is no such choice: a widget restarted from an older window inherited it, and
# hands it to every window it opens.
FLAGS_VARIABLE = "QTWEBENGINE_CHROMIUM_FLAGS"
OLD_DEFAULT_FLAGS = "--disable-gpu-compositing --disable-features=CalculateNativeWinOcclusion"
if sys.platform == "win32" and os.environ.get(FLAGS_VARIABLE, OLD_DEFAULT_FLAGS) == OLD_DEFAULT_FLAGS:
    os.environ[FLAGS_VARIABLE] = "--disable-features=CalculateNativeWinOcclusion"

from PySide6.QtCore import QLockFile, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWebEngineCore import QWebEngineLoadingInfo, QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget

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
# The pages of the window, by the name their rafiq:// links use.
PAGE_PATHS = {"console": "/", "world": "/world"}
# Both pages' own background, the same as in index.html and world.css.
NIGHT = "#061a14"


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


OFFLINE_HTML = """<html><title>Workspace Console</title><body style="background:#061a14;color:#7fbaa1;font-family:Segoe UI,sans-serif;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center"><h2 style="color:#f0fdf4;font-weight:600">Connecting to local service…</h2>
<p>Workspace Console API on port {port} is not reachable yet. Retrying automatically.</p>{back}</div></body></html>"""

# On every page but the Console: without it, a World that can't load would leave
# no way back to a Console that works.
BACK_HTML = '<p><a href="rafiq://console" style="color:#5eead4">← Console</a></p>'

# Shown instead of the dashboard when the daemon on the port is running older
# code than this window. Deliberately not auto-retried: only quitting the widget
# changes it, and a page that silently swaps itself out when that happens would
# hide the one action the user has to take.
STALE_HTML = """<html><title>Workspace Console</title><body style="background:#061a14;color:#7fbaa1;font-family:Segoe UI,sans-serif;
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
        if url.scheme() == "rafiq" and url.host() in PAGE_PATHS:
            name = url.host()
            QTimer.singleShot(0, lambda: self._window.show_page(name))
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


class PageView(QWebEngineView):
    """One page of the window, which keeps trying until the service answers."""

    def __init__(self, window, port, path):
        super().__init__(window)
        self._port = port
        self._url = QUrl(f"http://127.0.0.1:{port}{path}")
        self.setPage(_MissionControlPage(window, self))
        self.page().setBackgroundColor(QColor(NIGHT))
        self._retry = QTimer(self)
        self._retry.setInterval(3000)
        self._retry.timeout.connect(self._try_again)
        self._is_placeholder = False
        self.loadStarted.connect(self._paint_backing)
        # Not loadFinished: it also says "failed" when a rafiq:// link is turned
        # down, and each click on one replaced the page with "Connecting...".
        self.page().loadingChanged.connect(self._on_loading_changed)

    def _paint_backing(self):
        # Qt draws the page on a surface of its own. For the moment after a
        # resize when Chromium has no picture yet, that surface is what shows,
        # and it is black unless told otherwise; the page's own background
        # colour doesn't reach it.
        for surface in self.findChildren(QQuickWidget):
            surface.setClearColor(QColor(NIGHT))

    def open(self):
        self._is_placeholder = False
        self.load(self._url)

    def _try_again(self):
        # Starting over would cut off a page that is only slow, every time.
        if not self.page().isLoading():
            self.open()

    def show_stale(self):
        self._show_placeholder(STALE_HTML)

    def show_offline(self):
        self._show_placeholder(OFFLINE_HTML)

    def _show_placeholder(self, html):
        self._is_placeholder = True
        back = "" if self._url.path() == PAGE_PATHS["console"] else BACK_HTML
        self.setHtml(html.format(port=self._port, back=back), self._url)

    def _on_loading_changed(self, info):
        self._paint_backing()
        if info.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus:
            self.show_offline()
            self._retry.start()
        elif info.status() == QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus and not self._is_placeholder:
            # Only for the real page: the placeholder loads fine as well, and
            # used to end the retrying it promises.
            self._retry.stop()


class MissionControlWindow(QMainWindow):
    """The Workspace Console and Rafiq World, one shown at a time. Both stay
    loaded, so going back and forth keeps the scroll position and the camera;
    the hidden World sees that it is hidden and stops drawing."""

    TITLE = "Workspace Console"

    def __init__(self, port, stale=False):
        super().__init__()
        self.port = port
        self.setWindowTitle(self.TITLE)
        self.setMinimumSize(900, 600)
        self.setStyleSheet(f"QMainWindow {{ background: {NIGHT}; }}")

        self._stack = QStackedWidget(self)
        self.setCentralWidget(self._stack)
        self._views = {}
        console = self._add_page("console")
        if stale:
            console.show_stale()
        else:
            console.open()

        self._settings = QSettings("Rafiq", "MissionControl")
        geo = self._settings.value("geometry")
        if geo is None or not self.restoreGeometry(geo):
            self.resize(1280, 820)
        self._apply_taskbar_identity()

    def _add_page(self, name):
        view = PageView(self, self.port, PAGE_PATHS[name])
        view.titleChanged.connect(lambda _: self._show_title())
        self._views[name] = view
        self._stack.addWidget(view)
        return view

    def _show_title(self):
        self.setWindowTitle(self._stack.currentWidget().title() or self.TITLE)

    def show_page(self, name):
        # The World is loaded the first time it is asked for: its graphics
        # memory is wasted on whoever only came for the Console.
        view = self._views.get(name)
        if view is None:
            view = self._add_page(name)
            view.open()
        self._stack.setCurrentWidget(view)
        self._show_title()
        # Or the page doesn't get the keyboard until it is clicked.
        view.setFocus()

    def _apply_taskbar_identity(self):
        apply_window_taskbar_identity(
            self,
            app_id=MISSION_CONTROL_APP_ID,
            script_path=Path(__file__).resolve(),
            display_name=self.TITLE,
        )

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_taskbar_identity()

    def restart_daemon_and_reload(self):
        for view in self._views.values():
            view.show_offline()
        QApplication.processEvents()
        restart_stale_daemon(self.port)
        for view in self._views.values():
            view.open()

    def bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self._settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(event)


def main():
    # Own taskbar identity (otherwise Windows groups it under python.exe)
    set_process_app_id(MISSION_CONTROL_APP_ID)

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName(MissionControlWindow.TITLE)

    # Single instance: ask an existing window to come forward, then exit
    probe = QLocalSocket()
    probe.connectToServer(INSTANCE_KEY)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.waitForBytesWritten(300)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(INSTANCE_KEY)
    instance_server = QLocalServer()
    instance_server.listen(INSTANCE_KEY)

    try:
        app.setWindowIcon(make_rafiq_icon())
        ensure_windows_shortcuts()
    except Exception:
        app.setWindowIcon(QIcon(make_rafiq_pixmap()))

    port = get_port()
    ensure_server(port)

    window = MissionControlWindow(port, stale=server_is_stale(port))
    instance_server.newConnection.connect(
        lambda: (instance_server.nextPendingConnection(), window.bring_to_front())
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
