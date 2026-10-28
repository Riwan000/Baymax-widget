"""Entry point: always-on-top widget showing live Claude Code CLI sessions."""

from datetime import datetime
from pathlib import Path
import sys
import winsound

from PySide6.QtCore import QLockFile, QProcess, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import status_store
from ui.avatar_window import AvatarWindow
from ui.game_window import GameWindow, SINGLE_INSTANCE_SERVER_NAME
from ui.main_window import MainWindow
from ui.permission_popup import PermissionPopup


POLL_INTERVAL_MS = 2000
LOCK_PATH = status_store.STATUS_DIR / "_widget.lock"
FOCUS_SCRIPT_PATH = Path(__file__).resolve().parent / "focus_session.ps1"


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


def quit_if_idle(app):
    """Closes the widget once no session status file remains - it exists
    only to show live Claude Code sessions, so once the last one's
    SessionEnd hook removes its file there's nothing left to display.
    Runs off the same poll timer as window.refresh(); QApplication.quit()
    is a no-op if the app is already quitting."""
    if not status_store.get_sessions():
        app.quit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    # One widget at a time: a second launch (e.g. from a startup shortcut
    # while one is already running) would silently show two overlapping
    # copies, one of which may be running stale code. QLockFile self-heals
    # if the previous owner crashed without releasing the lock.
    status_store.STATUS_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(LOCK_PATH))
    lock.setStaleLockTime(0)  # 0 = a lock from a dead process is always reclaimable
    if not lock.tryLock(100):
        print("Claude Sessions widget is already running.", file=sys.stderr)
        sys.exit(0)

    # Initialize SQLite memory
    try:
        from companion.brain import memory
        memory.init_db()
    except Exception:
        pass

    # Launch background Telegram bridge thread if configured
    try:
        import asyncio
        import threading
        from companion.telegram_bridge import config
        from companion.telegram_bridge.bot import create_telegram_app
        from companion.telegram_bridge.watcher import SessionWatcher

        cfg = config.load_config()
        bot_token = cfg.get("bot_token")
        allowed_id = cfg.get("allowed_user_id")

        if bot_token:
            def _run_telegram():
                log_file = Path(__file__).resolve().parent / "companion" / "outputs" / "telegram.log"
                log_file.parent.mkdir(parents=True, exist_ok=True)

                def _log(msg):
                    try:
                        with open(log_file, "a", encoding="utf-8") as f:
                            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
                    except Exception:
                        pass

                async def _telegram_main():
                    try:
                        _log("Starting Telegram Bot initialization...")
                        t_app = create_telegram_app(bot_token)
                        await t_app.initialize()
                        await t_app.start()
                        await t_app.updater.start_polling()

                        bot_info = await t_app.bot.get_me()
                        _log(f"SUCCESS: Connected to Telegram as @{bot_info.username}")

                        if allowed_id:
                            _log(f"Starting SessionWatcher for User ID {allowed_id}")
                            watcher = SessionWatcher(t_app.bot, allowed_id)
                            await watcher.run_loop(poll_interval=2.0)
                        else:
                            _log("No allowed_user_id; waiting for /start pairing...")
                            while True:
                                await asyncio.sleep(10)
                    except Exception as err:
                        _log(f"ERROR: {err}")

                t_loop = asyncio.new_event_loop()
                asyncio.set_event_loop(t_loop)
                t_loop.run_until_complete(_telegram_main())

            th = threading.Thread(target=_run_telegram, daemon=True, name="BaymaxTelegramThread")
            th.start()
    except Exception:
        pass

    # Launch background Mission Control Web API server
    try:
        from companion.dashboard.server import start_in_thread
        dash_log = Path(__file__).resolve().parent / "companion" / "outputs" / "dashboard.log"
        dash_log.parent.mkdir(parents=True, exist_ok=True)

        def _log_dashboard(msg):
            try:
                with open(dash_log, "a", encoding="utf-8") as f:
                    f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
            except Exception:
                pass

        start_in_thread(log=_log_dashboard)
    except Exception:
        pass

    window = MainWindow()
    avatar = AvatarWindow()
    window.set_anchor_avatar(avatar)
    avatar.show()

    game_window = GameWindow()

    # Single-instance IPC server for Desktop shortcut
    ipc_server = QLocalServer()
    ipc_server.removeServer(SINGLE_INSTANCE_SERVER_NAME)
    ipc_server.listen(SINGLE_INSTANCE_SERVER_NAME)

    def handle_ipc_connection():
        client_sock = ipc_server.nextPendingConnection()
        if client_sock:
            client_sock.waitForReadyRead(100)
            game_window.showNormal()
            game_window.raise_()
            game_window.activateWindow()
            client_sock.disconnectFromServer()

    ipc_server.newConnection.connect(handle_ipc_connection)

    icon_ok = make_tray_icon(TRAY_COLOR_OK)
    icon_permission = make_tray_icon(TRAY_COLOR_PERMISSION)

    tray = QSystemTrayIcon(icon_ok, app)
    tray.setToolTip("Baymax Developer Companion — Online 🟢")

    # Mirror the permission state in the tray so it's visible even while
    # the window itself is hidden. Only touch the icon on actual changes -
    # this fires on every 2s poll.
    tray_state = {"permission": False}

    def sync_tray_icon(needs_permission):
        if needs_permission == tray_state["permission"]:
            return
        tray_state["permission"] = needs_permission
        tray.setIcon(icon_permission if needs_permission else icon_ok)
        tray.setToolTip(
            "Claude Sessions — needs permission" if needs_permission else "Claude Sessions"
        )

    window.permission_state_changed.connect(sync_tray_icon)

    def show_task_completed(session):
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass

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
        try:
            from companion.game.engine import get_game_engine
            game = get_game_engine()
            game.advance_quest("quest_ai", 1)
            game.add_xp(20, f"AI task completed: {session.project}")
            game.unlock_achievement("first_blood")
            game.adjust_energy(-2, "Agent turn")
        except Exception:
            pass

    window.task_completed.connect(show_task_completed)

    def show_token_warning(project, total):
        tray_state["last_completed_pid"] = None
        formatted = status_store.format_tokens_precise(total)
        tray.showMessage(
            "Claude Sessions",
            f"{project} has exceeded 150k tokens ({formatted}).\n\n"
            "Large contexts can become slower and more expensive. "
            "Consider starting a new Claude session.",
            QSystemTrayIcon.Warning,
            10000,
        )
        try:
            from companion.game.engine import get_game_engine
            get_game_engine().unlock_achievement("token_titan")
        except Exception:
            pass

    window.token_warning.connect(show_token_warning)

    def show_inactive_notification(project):
        tray_state["last_completed_pid"] = None
        tray.showMessage(
            "Claude Sessions",
            f"Session '{project}' was removed due to 15 minutes of inactivity.",
            QSystemTrayIcon.Information,
            5000,
        )

    window.session_inactive.connect(show_inactive_notification)

    def on_tray_message_clicked():
        pid = tray_state.pop("last_completed_pid", None)
        if pid and FOCUS_SCRIPT_PATH.exists():
            QProcess.startDetached(
                "powershell.exe",
                [
                    "-NoProfile",
                    "-ExecutionPolicy", "Bypass",
                    "-File", str(FOCUS_SCRIPT_PATH),
                    "-ShellPid", str(pid),
                ],
            )

    tray.messageClicked.connect(on_tray_message_clicked)

    def on_avatar_clicked():
        if window.isVisible():
            window.hide()
            avatar.set_paused(False)
            avatar.set_bubble_visible(True)
            toggle_action.setText("Show")
        else:
            window.position_above(avatar.x(), avatar.y(), avatar.width())
            window.show()
            window.raise_()
            avatar.set_paused(True)
            avatar.set_bubble_visible(False)
            toggle_action.setText("Hide")

    avatar.clicked.connect(on_avatar_clicked)

    # --- Permission popup ---
    # Keeps a reference so we can refresh it instead of creating a new one.
    _perm_state = {"popup": None}

    def on_permission_clicked(sessions):
        existing = _perm_state["popup"]
        if existing is not None and existing.isVisible():
            # Refresh cards in the open popup (e.g. a new session just joined)
            existing.update_sessions(sessions)
            existing.raise_()
            return
        popup = PermissionPopup(sessions)
        popup.position_above(avatar.x(), avatar.y(), avatar.width())
        popup.show()
        popup.raise_()
        _perm_state["popup"] = popup

    avatar.permission_clicked.connect(on_permission_clicked)


    menu = QMenu()

    toggle_action = QAction("Show")

    def toggle_visibility():
        if window.isVisible():
            window.hide()
            avatar.set_paused(False)
            avatar.set_bubble_visible(True)
            toggle_action.setText("Show")
        else:
            if avatar_action.isChecked() and avatar.isVisible():
                window.position_above(avatar.x(), avatar.y(), avatar.width())
                avatar.set_paused(True)
                avatar.set_bubble_visible(False)
            window.show()
            window.raise_()
            toggle_action.setText("Hide")

    toggle_action.triggered.connect(toggle_visibility)
    menu.addAction(toggle_action)

    def open_game_companion():
        game_window.showNormal()
        game_window.raise_()
        game_window.activateWindow()

    game_action = QAction("Open Baymax Dashboard 🎮")
    game_action.triggered.connect(open_game_companion)
    menu.addAction(game_action)

    def open_mission_control():
        dash_script = Path(__file__).resolve().parent / "companion" / "dashboard" / "app_window.py"
        pythonw_cand = Path(__file__).resolve().parent / ".venv" / "Scripts" / "pythonw.exe"
        if not pythonw_cand.exists():
            pythonw_cand = Path(sys.executable)
        QProcess.startDetached(str(pythonw_cand), [str(dash_script)])

    dashboard_action = QAction("Open Mission Control 🚀")
    dashboard_action.triggered.connect(open_mission_control)
    menu.addAction(dashboard_action)

    avatar_action = QAction("Avatar Mode")
    avatar_action.setCheckable(True)
    avatar_action.setChecked(True)

    def on_avatar_mode_toggled(checked):
        if checked:
            avatar.show()
            avatar.set_sessions(status_store.get_sessions())
            if window.isVisible():
                window.position_above(avatar.x(), avatar.y(), avatar.width())
                avatar.set_paused(True)
                avatar.set_bubble_visible(False)
        else:
            avatar.hide()
            avatar.set_paused(False)
            avatar.set_bubble_visible(True)
            window.show()
            window.raise_()
            toggle_action.setText("Hide")

    avatar_action.toggled.connect(on_avatar_mode_toggled)
    menu.addAction(avatar_action)

    clear_action = QAction("Clear finished")
    clear_action.triggered.connect(lambda: (status_store.clear_finished(), window.refresh()))
    menu.addAction(clear_action)

    menu.addSeparator()

    def show_vitals():
        try:
            from companion.health.sensor import health_manager
            card = health_manager.format_summary_card()
            tray.showMessage("Baymax Health Vitals", card, QSystemTrayIcon.Information, 8000)
        except Exception:
            pass

    vitals_action = QAction("Health Vitals 🏥")
    vitals_action.triggered.connect(show_vitals)
    menu.addAction(vitals_action)

    def log_water_tray():
        try:
            from companion.health.sensor import health_manager
            health_manager.ergonomics.log_water(1)
            tray.showMessage("Baymax", "Glass of water logged! Keep hydrating. 💧", QSystemTrayIcon.Information, 3000)
        except Exception:
            pass

    water_action = QAction("Log Water 💧")
    water_action.triggered.connect(log_water_tray)
    menu.addAction(water_action)

    def open_openrouter_portal():
        import os
        try:
            os.startfile("https://openrouter.ai/credits")
        except Exception:
            pass

    openrouter_action = QAction("OpenRouter Credits: ... 🪙")
    openrouter_action.triggered.connect(open_openrouter_portal)
    menu.addAction(openrouter_action)

    menu.addSeparator()

    quit_action = QAction("Quit")
    quit_action.triggered.connect(app.quit)
    menu.addAction(quit_action)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: toggle_visibility() if reason == QSystemTrayIcon.Trigger else None
    )
    tray.show()

    def sync_hide_state():
        toggle_action.setText("Show" if not window.isVisible() else "Hide")
        if not window.isVisible():
            avatar.set_paused(False)
            avatar.set_bubble_visible(True)

    window.hidden_to_tray.connect(sync_hide_state)

    def on_poll():
        window.refresh()
        sessions = status_store.get_sessions()
        if avatar_action.isChecked():
            avatar.set_sessions(sessions)
        else:
            quit_if_idle(app)

        # Poll developer health sensors
        try:
            from companion.health.sensor import health_manager
            health_alerts = health_manager.update()
            for alert in health_alerts:
                tray.showMessage("Baymax Health Alert", alert, QSystemTrayIcon.Warning, 9000)
        except Exception:
            pass

        # Update OpenRouter credits in tray menu
        try:
            import openrouter_credits
            cr = openrouter_credits.get_credits()
            if cr.get("status") == "ok":
                openrouter_action.setText(f"OpenRouter: {cr.get('formatted')} 🪙")
            elif cr.get("status") == "no_key":
                openrouter_action.setText("OpenRouter: No Key 🪙")
        except Exception:
            pass

    # Initial sync
    on_poll()

    timer = QTimer()
    timer.timeout.connect(on_poll)
    timer.start(POLL_INTERVAL_MS)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
