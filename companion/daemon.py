"""Unified 24/7 Background Daemon for Baymax: Personal AI Developer Companion.

Runs seamlessly in the background (via pythonw.exe):
1. Roaming / Sleepy Desktop Avatar on the Windows Taskbar (AvatarWindow).
2. Mobile Remote Bridge to Telegram (@riwa_baymax_bot) for 1-tap approvals & phone chat.
3. Continuous Developer Health & Circadian Sensor (idle tracking, 20-20-20, posture, late night).
4. System Tray Icon with quick health vitals and session toggles.
"""

import asyncio
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QLockFile, QProcess, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import status_store
from companion.brain import memory
from companion.health.sensor import health_manager
from companion.telegram_bridge import config
from companion.telegram_bridge.bot import create_telegram_app
from companion.telegram_bridge.watcher import SessionWatcher
from ui.avatar_window import AvatarWindow
from ui.main_window import MainWindow
from ui.permission_popup import PermissionPopup

LOCK_PATH = status_store.STATUS_DIR / "_baymax_daemon.lock"
FOCUS_SCRIPT_PATH = PROJECT_ROOT / "focus_session.ps1"
POLL_INTERVAL_MS = 2000

TRAY_COLOR_OK = "#22c55e"
TRAY_COLOR_PERMISSION = "#ef4444"


def make_tray_icon(color=TRAY_COLOR_OK):
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(8, 8, 48, 48)
    painter.end()
    return QIcon(pixmap)


def start_telegram_bridge(bot_token: str, allowed_user_id: int):
    """Runs python-telegram-bot and SessionWatcher in a dedicated background async thread."""
    async def run():
        try:
            app = create_telegram_app(bot_token)
            await app.initialize()
            await app.start()
            await app.updater.start_polling()

            bot_info = await app.bot.get_me()
            print(f"[Baymax Daemon] Connected to Telegram as @{bot_info.username}")

            if allowed_user_id:
                watcher = SessionWatcher(app.bot, allowed_user_id)
                # Run watcher loop concurrently
                watcher_task = asyncio.create_task(watcher.run_loop(poll_interval=2.0))
                await watcher_task
            else:
                # Keep alive until user sends /start to pair their phone
                while True:
                    await asyncio.sleep(10)
        except Exception as e:
            print(f"[Baymax Daemon] Telegram bridge error: {e}", file=sys.stderr)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(run())


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    # Single-instance guard
    status_store.STATUS_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(LOCK_PATH))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        print("Baymax Daemon is already running.", file=sys.stderr)
        sys.exit(0)

    # Initialize SQLite database
    memory.init_db()

    # Desktop Avatar & Session Window
    window = MainWindow()
    avatar = AvatarWindow()
    window.set_anchor_avatar(avatar)
    avatar.show()

    # Launch Telegram Bridge in background thread if configured
    cfg = config.load_config()
    bot_token = cfg.get("bot_token")
    allowed_id = cfg.get("allowed_user_id")

    if bot_token:
        t_thread = threading.Thread(
            target=start_telegram_bridge,
            args=(bot_token, allowed_id),
            daemon=True,
            name="BaymaxTelegramThread",
        )
        t_thread.start()

    # Tray Setup
    icon_ok = make_tray_icon(TRAY_COLOR_OK)
    icon_permission = make_tray_icon(TRAY_COLOR_PERMISSION)
    tray = QSystemTrayIcon(icon_ok, app)
    tray.setToolTip("Baymax Developer Companion — Online 🟢")

    tray_state = {"permission": False, "last_completed_pid": None}

    def sync_tray_icon(needs_permission):
        if needs_permission == tray_state["permission"]:
            return
        tray_state["permission"] = needs_permission
        tray.setIcon(icon_permission if needs_permission else icon_ok)
        tray.setToolTip(
            "Baymax — Approval Needed 🚨" if needs_permission else "Baymax Developer Companion — Online 🟢"
        )

    window.permission_state_changed.connect(sync_tray_icon)

    # Toast notifications for task completion
    def show_task_completed(session):
        duration_text = f"{session.turn_duration:.1f}s" if session.turn_duration > 0 else "done"
        task_preview = session.task or session.prompt or "Task finished"
        if len(task_preview) > 120:
            task_preview = task_preview[:117] + "…"

        tray_state["last_completed_pid"] = session.shell_pid
        tool_label = session.tool.capitalize() if session.tool else "AI"
        tray.showMessage(
            f"Task Finished — {session.project}",
            f"Completed in {duration_text} ({tool_label})\n{task_preview}",
            QSystemTrayIcon.Information,
            7000,
        )

    window.task_completed.connect(show_task_completed)

    # Click handling for avatar and tray
    def on_avatar_clicked():
        if window.isVisible():
            window.hide()
            avatar.set_paused(False)
            avatar.set_bubble_visible(True)
            toggle_action.setText("Show Sessions")
        else:
            window.position_above(avatar.x(), avatar.y(), avatar.width())
            window.show()
            window.raise_()
            avatar.set_paused(True)
            avatar.set_bubble_visible(False)
            toggle_action.setText("Hide Sessions")

    avatar.clicked.connect(on_avatar_clicked)

    _perm_state = {"popup": None}

    def on_permission_clicked(sessions):
        existing = _perm_state["popup"]
        if existing is not None and existing.isVisible():
            existing.update_sessions(sessions)
            existing.raise_()
            return
        popup = PermissionPopup(sessions)
        popup.position_above(avatar.x(), avatar.y(), avatar.width())
        popup.show()
        popup.raise_()
        _perm_state["popup"] = popup

    avatar.permission_clicked.connect(on_permission_clicked)

    # Tray Menu
    menu = QMenu()

    status_header = QAction("Baymax: Online 🟢")
    status_header.setEnabled(False)
    menu.addAction(status_header)

    menu.addSeparator()

    toggle_action = QAction("Show Sessions")
    toggle_action.triggered.connect(on_avatar_clicked)
    menu.addAction(toggle_action)

    def show_vitals():
        card = health_manager.format_summary_card()
        tray.showMessage("Baymax Health Vitals", card, QSystemTrayIcon.Information, 8000)

    vitals_action = QAction("Health Vitals 🏥")
    vitals_action.triggered.connect(show_vitals)
    menu.addAction(vitals_action)

    def log_water_tray():
        health_manager.ergonomics.log_water(1)
        tray.showMessage("Baymax", "Glass of water logged! Keep hydrating. 💧", QSystemTrayIcon.Information, 3000)

    water_action = QAction("Log Water 💧")
    water_action.triggered.connect(log_water_tray)
    menu.addAction(water_action)

    def trigger_stretch():
        tray.showMessage(
            "Baymax Posture Check",
            "1. Roll shoulders backward 5 times.\n2. Look 20 ft away for 20 sec.\n3. Take a deep breath. 🧘",
            QSystemTrayIcon.Information,
            6000,
        )

    stretch_action = QAction("Ergonomics & Stretch 🧘")
    stretch_action.triggered.connect(trigger_stretch)
    menu.addAction(stretch_action)

    menu.addSeparator()

    quit_action = QAction("Quit Baymax")
    quit_action.triggered.connect(app.quit)
    menu.addAction(quit_action)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: on_avatar_clicked() if reason == QSystemTrayIcon.Trigger else None
    )
    tray.show()

    # Periodic background poll loop (2s)
    def on_poll():
        window.refresh()
        sessions = status_store.get_sessions()
        avatar.set_sessions(sessions)

        # Poll developer health sensors (Windows idle, focus streak, late night)
        alerts = health_manager.update()
        for alert in alerts:
            tray.showMessage("Baymax Health Alert", alert, QSystemTrayIcon.Warning, 9000)

    # Initial sync
    on_poll()

    timer = QTimer()
    timer.timeout.connect(on_poll)
    timer.start(POLL_INTERVAL_MS)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
