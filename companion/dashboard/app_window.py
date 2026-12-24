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
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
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

from PySide6.QtCore import QLockFile, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWebEngineCore import QWebEngineLoadingInfo, QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget

import status_store
from logging_setup import LOG_PATH, configure_logging
from permission_delivery import is_remotely_answerable
import widget_control
from companion.dashboard.server import SOURCE_HASH, get_port, start_in_thread
from companion.dashboard.icon import (
    MISSION_CONTROL_APP_ID,
    apply_window_taskbar_identity,
    ensure_icon,
    ensure_windows_shortcuts,
    make_rafiq_icon,
    make_rafiq_pixmap,
    set_process_app_id,
)

logger = logging.getLogger("rafiq.console")
# Not rafiq.log: Windows can't rotate a file that a second process, the widget,
# has open.
CONSOLE_LOG_PATH = LOG_PATH.with_name("console.log")

INSTANCE_KEY = "rafiq-mission-control"
# The pages of the window, by the name their rafiq:// links use.
PAGE_PATHS = {"console": "/", "world": "/world"}
# How long the World stays loaded out of sight. Its graphics memory is better
# spent on whatever the user went back to, but a quick look at the Console
# should not cost a reload.
UNLOAD_AFTER_MS = 5 * 60 * 1000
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


def serve_while_off(port):
    start_in_thread(port, log=logger.info, keep_trying=True, serve_while=widget_control.is_off)


def ensure_server(port):
    """Uses the daemon's server if it's up, otherwise starts one in-process.
    True if that one goes on serving whenever Rafiq is off."""
    if server_alive(port):
        return False
    is_off = widget_control.is_off()
    if is_off:
        serve_while_off(port)
    else:
        start_in_thread(port)
    for _ in range(40):
        if server_alive(port, timeout=0.3):
            break
        time.sleep(0.1)
    return is_off


PLACEHOLDER_HTML = """<html><title>Workspace Console</title><body style="background:#061a14;color:#7fbaa1;font-family:Segoe UI,sans-serif;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center;max-width:520px;line-height:1.5">
<h2 style="color:#f0fdf4;font-weight:600">{title}</h2>{body}</div></body></html>"""

OFFLINE_HTML = PLACEHOLDER_HTML.replace("{title}", "Connecting…").replace(
    "{body}", "<p>Rafiq isn't answering yet. Retrying automatically.</p>{back}"
)

# On every page but the Console: without it, a World that can't load would leave
# no way back to a Console that works.
BACK_HTML = '<p><a href="rafiq://console" style="color:#5eead4">← Console</a></p>'

UPDATING_HTML = PLACEHOLDER_HTML.format(
    title="Updating Rafiq…", body="<p>This takes a few seconds.</p>"
)
WAITING_HTML = PLACEHOLDER_HTML.format(
    title="Updating Rafiq…",
    body="<p>A permission request is waiting for an answer. "
    "The update continues once it is answered or expires.</p>",
)
# The only one that asks for anything, and only after the automatic restart
# has failed: retrying that by itself could kill and start the widget forever.
UPDATE_FAILED_HTML = PLACEHOLDER_HTML.format(
    title="Rafiq couldn't update itself",
    body='''<p style="margin-top:20px"><a href="rafiq://restart" style="display:inline-block;padding:9px 18px;
background:#00a86b;color:#f0fdf4;font-weight:600;text-decoration:none;border-radius:6px">Try again</a></p>
<p style="font-size:13px;margin-top:16px">If that doesn't help, run <b>scripts\\stop_rafiq.ps1</b>
and then <b>scripts\\start_rafiq.ps1</b>.</p>''',
)

RESTART_WAIT_SECONDS = 30
MAX_LAUNCHES = 2
RELAUNCH_DELAY_SECONDS = 1
PENDING_CHECK_MS = 1000
OFF_CHECK_MS = 500
# Past the hooks' own 120s limit nobody is listening for the answer any more. A
# hook that crashed leaves its request on disk, and must not block updates.
MAX_PENDING_WAIT_SECONDS = 130


def permission_is_pending():
    """Whether a hook may be waiting for an answer the widget has to deliver."""
    return any(is_remotely_answerable(s) for s in status_store.get_sessions())


def port_owner(port):
    """Pid of the process listening on the loopback port, or 0."""
    result = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
    )
    for line in result.stdout.splitlines():
        parts = line.split()
        # A listener is told by its empty remote end: the state is translated.
        if len(parts) >= 5 and parts[1] == f"127.0.0.1:{port}" and parts[2] == "0.0.0.0:0":
            return int(parts[-1]) if parts[-1].isdigit() else 0
    return 0


def stop_stale_daemon(port):
    """Ends the widget serving the port. True if the port is free afterwards."""
    info = QLockFile(str(status_store.STATUS_DIR / "_widget.lock")).getLockInfo()
    pid = info[0] if info and isinstance(info[0], int) else 0
    # Both have to agree: this runs without anyone clicking, and the pid in a
    # lock left by a crash can belong to any program by now.
    owner = port_owner(port)
    if pid <= 0 or pid == os.getpid() or pid != owner:
        is_free = not server_alive(port)
        logger.info("No widget stopped: lock pid %s, port owner %s, port free: %s", pid, owner, is_free)
        return is_free
    # Not /T: a Console opened from the tray is a child of the widget, so
    # ending the whole tree closed the very window that asked for this.
    logger.info("Stopping outdated widget, pid %s", pid)
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/F"], capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
    )
    for _ in range(25):
        if not server_alive(port, timeout=0.2):
            return True
        time.sleep(0.1)
    logger.warning("Port %s still answers after stopping pid %s", port, pid)
    return False


def _launch_widget():
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if exe.name.lower() == "python.exe" and pythonw.exists():
        exe = pythonw
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    process = subprocess.Popen(
        [str(exe), str(PROJECT_ROOT / "app.py")], cwd=str(PROJECT_ROOT), creationflags=flags
    )
    logger.info("Started widget, pid %s", process.pid)
    return process


def restart_stale_daemon(port):
    """Replaces an outdated widget with one running this code. True only when
    the new one answers and really is current.

    A replacement that exits before answering is started once more: the old
    widget is already gone by then, so giving up leaves the user with none. One
    that is still running is only waited for, since it holds the widget's lock
    and a second copy would just exit."""
    if widget_control.keeper_is_running():
        # It replaces the widget itself, without losing the day's counts, or has
        # kept the old one because the new one doesn't start. Ending that would
        # leave the user with none. Its own older page works until then.
        deadline = time.monotonic() + RESTART_WAIT_SECONDS
        while time.monotonic() < deadline:
            if server_alive(port, timeout=0.3):
                return True
            time.sleep(0.2)
        return False
    if not stop_stale_daemon(port):
        return False
    process = _launch_widget()
    launches = 1
    deadline = time.monotonic() + RESTART_WAIT_SECONDS
    while time.monotonic() < deadline:
        info = probe_server(port, timeout=0.3)
        if info is not None:
            is_current = info.get("source") == SOURCE_HASH
            logger.info("Widget answers, current: %s", is_current)
            return is_current
        if launches < MAX_LAUNCHES and process.poll() is not None:
            # Code 0 is how a widget leaves when it finds another one running.
            logger.warning("Widget exited with code %s before answering; starting it again", process.poll())
            time.sleep(RELAUNCH_DELAY_SECONDS)
            process = _launch_widget()
            launches += 1
            deadline = time.monotonic() + RESTART_WAIT_SECONDS
        time.sleep(0.2)
    logger.error("No answer from the widget after %s start(s); exit code %s", launches, process.poll())
    return False


class _MissionControlPage(QWebEnginePage):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        # "baymax" is the pre-rename scheme. It stays accepted because a page
        # already loaded by an older build can still post it, and a rejected
        # click would look like the restart button is broken.
        if url.scheme() in ("rafiq", "baymax") and url.host() == "restart":
            QTimer.singleShot(0, self._window.update_service)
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
        self._url = QUrl(f"http://127.0.0.1:{port}{path}")
        self.setPage(_MissionControlPage(window, self))
        self.page().setBackgroundColor(QColor(NIGHT))
        self._retry = QTimer(self)
        self._retry.setInterval(3000)
        self._retry.timeout.connect(self._try_again)
        self._is_placeholder = False
        self._when_shown = None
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

    def unload_when_unseen(self, after_ms):
        """Gives the page's memory back once it has been out of sight this long.
        Qt loads it again by itself when it is next shown."""
        self._unload = QTimer(self)
        self._unload.setSingleShot(True)
        self._unload.setInterval(after_ms)
        self._unload.timeout.connect(self._discard)
        self.page().visibleChanged.connect(self._on_visible_changed)

    def _on_visible_changed(self, is_visible):
        if is_visible:
            self._unload.stop()
            action, self._when_shown = self._when_shown, None
            if action:
                action()
        else:
            self._unload.start()

    def _discard(self):
        # Chromium refuses to discard a page that can be seen.
        if not self.page().isVisible():
            self.page().setLifecycleState(QWebEnginePage.LifecycleState.Discarded)

    def _is_unloaded(self):
        return self.page().lifecycleState() == QWebEnginePage.LifecycleState.Discarded

    def open(self):
        # Loading wakes an unloaded page behind the other one: it starts with
        # no width, so it hides its side panel, and nothing unloads it again.
        if self._is_unloaded() and not self.page().isVisible():
            self._when_shown = self.open
            return
        self._is_placeholder = False
        self.load(self._url)

    def _try_again(self):
        # Starting over would cut off a page that is only slow, every time.
        if not self.page().isLoading():
            self.open()

    def show_notice(self, html):
        # Or a retry from before would put the outdated page over the notice.
        self._retry.stop()
        if self._is_unloaded() and not self.page().isVisible():
            self._when_shown = lambda: self.show_notice(html)
            return
        self._show_placeholder(html)

    def show_offline(self):
        back = "" if self._url.path() == PAGE_PATHS["console"] else BACK_HTML
        self._show_placeholder(OFFLINE_HTML.format(back=back))

    def _show_placeholder(self, html):
        self._is_placeholder = True
        self.setHtml(html, self._url)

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
    """The Workspace Console and Rafiq World, one shown at a time. The
    other stays loaded, so going back and forth keeps the scroll position and
    the camera; the hidden World stops drawing, and is unloaded after a while."""

    TITLE = "Workspace Console"
    _restart_done = Signal(bool)

    def __init__(self, port, stale=False, is_serving=False):
        super().__init__()
        self.port = port
        self.setWindowTitle(self.TITLE)
        self.setMinimumSize(900, 600)
        self.setStyleSheet(f"QMainWindow {{ background: {NIGHT}; }}")

        self._stack = QStackedWidget(self)
        self.setCentralWidget(self._stack)
        self._views = {}
        # What every page shows instead of itself while the service is replaced.
        self._notice = None
        self._is_updating = False
        self._is_serving = is_serving
        self._restart_done.connect(self._on_restart_done)
        console = self._add_page("console")
        if stale:
            self.update_service()
        else:
            console.open()

        self._settings = QSettings("Rafiq", "MissionControl")
        geo = self._settings.value("geometry")
        if geo is None or not self.restoreGeometry(geo):
            self.resize(1280, 820)
        self._apply_taskbar_identity()

        self._off_timer = QTimer(self)
        self._off_timer.timeout.connect(self._serve_while_off)
        self._off_timer.start(OFF_CHECK_MS)

    def _serve_while_off(self):
        """The pages come from the widget. Once it is switched off this window
        serves them itself, or the switch to turn it on again would be gone."""
        if self._is_serving or self._is_updating or not widget_control.is_off():
            return
        if server_alive(self.port, timeout=0.3):
            return
        self._is_serving = True
        serve_while_off(self.port)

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
            view.unload_when_unseen(UNLOAD_AFTER_MS)
            if self._notice:
                view.show_notice(self._notice)
            else:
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

    def _show_notice(self, html):
        if html == self._notice:
            return
        self._notice = html
        for view in self._views.values():
            view.show_notice(html)

    def update_service(self):
        """Replaces the outdated widget, then loads the pages from the new one."""
        if self._is_updating:
            return
        self._is_updating = True
        logger.info("Updating the widget")
        self._pending_deadline = time.monotonic() + MAX_PENDING_WAIT_SECONDS
        self._restart_when_idle()

    def _restart_when_idle(self):
        # The widget delivers the answer to a permission request, so ending it
        # now would throw away a click on Approve.
        if permission_is_pending() and time.monotonic() < self._pending_deadline:
            if self._notice != WAITING_HTML:
                logger.info("Waiting for a permission request to be answered")
            self._show_notice(WAITING_HTML)
            QTimer.singleShot(PENDING_CHECK_MS, self._restart_when_idle)
            return
        self._show_notice(UPDATING_HTML)
        # Not on this thread: it takes seconds, and the window would hang.
        threading.Thread(target=self._restart_in_background, daemon=True).start()

    def _restart_in_background(self):
        try:
            is_current = restart_stale_daemon(self.port)
        except (OSError, subprocess.SubprocessError):
            logger.exception("Rafiq could not be restarted")
            is_current = False
        self._restart_done.emit(is_current)

    def _on_restart_done(self, is_current):
        self._is_updating = False
        if not is_current:
            self._show_notice(UPDATE_FAILED_HTML)
            return
        self._notice = None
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

    # After the single-instance check: only one process may rotate the file.
    configure_logging(CONSOLE_LOG_PATH)

    try:
        app.setWindowIcon(make_rafiq_icon())
        ensure_windows_shortcuts()
    except Exception:
        app.setWindowIcon(QIcon(make_rafiq_pixmap()))

    port = get_port()
    is_serving = ensure_server(port)
    is_stale = server_is_stale(port) and not widget_control.keeper_is_running()

    window = MissionControlWindow(port, stale=is_stale, is_serving=is_serving)
    instance_server.newConnection.connect(
        lambda: (instance_server.nextPendingConnection(), window.bring_to_front())
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
