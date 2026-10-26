"""Baymax Mission Control as a standalone desktop app.

Opens the dashboard in its own native window (own taskbar icon, no browser
chrome). Runs as a separate process from the always-on widget so the ~150 MB
Chromium engine is only in memory while the window is open.

    .venv\\Scripts\\pythonw.exe companion\\dashboard\\app_window.py

- Single instance: launching again just brings the existing window forward.
- If the widget daemon isn't running, the app starts the API server itself.
- Closing the window only closes the app; the daemon keeps collecting data.
"""

from pathlib import Path
import sys
import time
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow

from companion.dashboard.server import get_port
from companion.dashboard.icon import ensure_icon, make_baymax_pixmap

INSTANCE_KEY = "baymax-mission-control"
APP_ID = "Riwano.Baymax.MissionControl"


def server_alive(port, timeout=0.6):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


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


OFFLINE_HTML = """<html><body style="background:#04110d;color:#8fb5a6;font-family:Segoe UI;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center"><h2 style="color:#e6f4ee">Baymax is waking up…</h2>
<p>Mission Control server on port {port} isn't reachable yet. Retrying.</p></div></body></html>"""


class MissionControlWindow(QMainWindow):
    def __init__(self, port):
        super().__init__()
        self.port = port
        self.url = QUrl(f"http://127.0.0.1:{port}/")
        self.setWindowTitle("Baymax Mission Control")
        self.setMinimumSize(900, 600)

        self.view = QWebEngineView(self)
        self.view.page().setBackgroundColor(Qt.black)
        self.view.titleChanged.connect(self.setWindowTitle)
        self.view.loadFinished.connect(self._on_load_finished)
        self.setCentralWidget(self.view)
        self.setStyleSheet("QMainWindow { background: #04110d; }")

        self._settings = QSettings("Baymax", "MissionControl")
        geo = self._settings.value("geometry")
        if geo is None or not self.restoreGeometry(geo):
            self.resize(1280, 820)

        self._retry = QTimer(self)
        self._retry.setInterval(3000)
        self._retry.timeout.connect(self.view.reload)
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


def main():
    # Own taskbar identity (otherwise Windows groups it under python.exe)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("Baymax Mission Control")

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
        app.setWindowIcon(QIcon(str(ensure_icon())))
    except Exception:
        app.setWindowIcon(QIcon(make_baymax_pixmap()))

    port = get_port()
    ensure_server(port)

    window = MissionControlWindow(port)
    instance_server.newConnection.connect(
        lambda: (instance_server.nextPendingConnection(), window.bring_to_front())
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
