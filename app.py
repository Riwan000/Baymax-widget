"""Entry point: always-on-top widget showing live Claude Code CLI sessions."""

import importlib
import logging
from pathlib import Path
import sys
import time
import winsound

from PySide6.QtCore import QLockFile, QProcess, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import widget_control

# Before the rest is imported: a file saved while this loads must count as newer
# than what is running, or the keeper would never notice it.
SOURCE_STAMP = widget_control.source_stamp()

import handover
import permission_delivery
import status_store
from logging_setup import RepeatFailureLogger, configure_logging
from ui.avatar_window import AvatarWindow
from ui.hydration_notification import HydrationNotification
from ui.icons import make_icon
from ui.main_window import MainWindow
from ui.permission_popup import PermissionPopup
from ui.todo_window import TodoWindow


logger = logging.getLogger("rafiq.app")
POLL_INTERVAL_MS = 2000
# Past the hooks' own 120s limit nobody waits for the answer any more.
MAX_PERMISSION_WAIT_SECONDS = 130
LOCK_PATH = status_store.STATUS_DIR / "_widget.lock"
PROJECT_DIR = Path(__file__).resolve().parent
FOCUS_SCRIPT_PATH = PROJECT_DIR / "focus_session.ps1"


TRAY_COLOR_OK = "#00a86b"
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


def start_services(proactive_queue, seen_alerts):
    """The background threads. Started only by the widget that holds the lock:
    two of them would fight over the Telegram bot and the dashboard's port."""
    # Launch background Telegram bridge thread if configured
    try:
        import asyncio
        import threading
        from companion.telegram_bridge import config, pairing
        from companion.telegram_bridge.bot import create_telegram_app
        from companion.telegram_bridge.watcher import SessionWatcher

        cfg = config.load_config()
        bot_token = cfg.get("bot_token")
        allowed_id = cfg.get("allowed_user_id")

        if bot_token:
            def _run_telegram():
                tg_logger = logging.getLogger("rafiq.telegram")

                async def _telegram_main():
                    from telegram.error import NetworkError

                    delay = 5
                    while True:
                        try:
                            tg_logger.info("Starting Telegram Bot initialization...")
                            t_app = create_telegram_app(bot_token)
                            await t_app.initialize()
                            await t_app.start()
                            await t_app.updater.start_polling()

                            bot_info = await t_app.bot.get_me()
                            tg_logger.info("Connected to Telegram as @%s", bot_info.username)
                            break
                        except (NetworkError, OSError) as exc:
                            tg_logger.warning(
                                "Telegram startup waiting for network (%s); retrying in %ds",
                                exc, delay,
                            )
                            try:
                                await t_app.stop()
                                await t_app.shutdown()
                            except Exception:
                                pass
                            await asyncio.sleep(delay)
                            delay = min(30, delay * 2)
                        except Exception:
                            tg_logger.exception("Telegram bridge stopped")
                            return

                    try:
                        # Re-read config instead of trusting the startup snapshot:
                        # pairing (/start <code>) binds a user while we're running,
                        # and a loop that only slept would never start alerts.
                        target_id = allowed_id
                        if not target_id:
                            # The code itself never goes to rafiq.log (logs get
                            # pasted into bug reports); only where to find it.
                            pairing.ensure_code()
                            tg_logger.warning(
                                "Telegram not paired. Pairing code (single use, "
                                "expires in %d min) is in %s",
                                pairing.PAIRING_TTL_SECONDS // 60, pairing.PAIRING_FILE,
                            )
                        while not target_id:
                            await asyncio.sleep(2)
                            target_id = config.load_config().get("allowed_user_id")
                        tg_logger.info("Starting SessionWatcher for User ID %s", target_id)
                        watcher = SessionWatcher(t_app.bot, target_id, seen_alerts)
                        await watcher.run_loop(poll_interval=2.0)
                    except Exception:
                        tg_logger.exception("Telegram bridge stopped")

                t_loop = asyncio.new_event_loop()
                asyncio.set_event_loop(t_loop)
                t_loop.run_until_complete(_telegram_main())

            th = threading.Thread(target=_run_telegram, daemon=True, name="RafiqTelegramThread")
            th.start()
    except Exception:
        logger.exception("Telegram bridge startup failed; bridge disabled")

    # Launch background Mission Control Web API server
    try:
        from companion.dashboard.server import start_in_thread
        start_in_thread(log=logging.getLogger("rafiq.dashboard").info, keep_trying=True)
    except Exception:
        logger.exception("Dashboard startup failed; Mission Control disabled")

    # Summarize finished Claude Code / Antigravity sessions into Rafiq's brain
    # (local Ollama only). Isolated like the threads above: whatever it hits,
    # the widget keeps running.
    try:
        from companion import session_learner
        session_learner.start_in_thread()
    except Exception:
        logger.exception("Session learner startup failed; session summaries disabled")

    # Proactive attention loop: the one component that speaks unprompted.
    # Off unless config.json enables it. It runs on its own thread, so it hands
    # suggestions to a plain queue that the GUI poll timer drains - that keeps
    # every tray/widget touch on the GUI thread without a cross-thread Qt signal.
    from companion import proactive as _proactive

    def _proactive_idle_provider():
        try:
            from companion.health.sensor import get_windows_idle_seconds
            return get_windows_idle_seconds()
        except Exception:
            return None

    def _enqueue_suggestion(suggestion):
        try:
            proactive_queue.put_nowait(suggestion)
        except Exception:
            logger.debug("Proactive queue full; dropping suggestion", exc_info=True)

    try:
        _proactive.start_in_thread(
            status_store.get_sessions,
            on_suggestion=_enqueue_suggestion,
            idle_provider=_proactive_idle_provider,
        )
    except Exception:
        logger.exception("Proactive loop startup failed; proactive suggestions disabled")


def preload_services():
    """Imports what start_services() needs while the old widget is still there.
    It takes seconds, and also proves that the new code can be imported."""
    for name in (
        "companion.proactive", "companion.session_learner",
        "companion.dashboard.server", "companion.telegram_bridge.bot",
        "companion.telegram_bridge.watcher",
    ):
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            # The dashboard's and the bridge's libraries are optional. A missing
            # module of our own is a broken update.
            missing = (exc.name or "").partition(".")[0]
            if missing in ("", "companion", "ui") or (PROJECT_DIR / f"{missing}.py").exists():
                raise


def restore_state(inherited, window, avatar):
    try:
        avatar.restore_position(inherited.get("avatar") or {})
        window._token_warned.update(inherited.get("token_warned") or ())
        window._prev_statuses.update(inherited.get("statuses") or {})
        handover.restore_counters(inherited.get("counters") or {})
        # Or his first moment on screen says there are no sessions.
        avatar.set_sessions(status_store.get_sessions())
    except Exception:
        # Written by another version. Defaults are better than no widget.
        logger.exception("Restoring the previous widget's state failed")


def main():
    from companion.dashboard.icon import (
        COMPANION_APP_ID,
        ensure_windows_shortcuts,
        make_rafiq_icon,
        set_process_app_id,
    )

    # Also covers the login entry and the hooks: off means off until the Console
    # switches it on again.
    if widget_control.is_off():
        print("Rafiq is switched off. Turn him on in the Workspace Console.", file=sys.stderr)
        sys.exit(0)

    is_takeover = "--takeover" in sys.argv[1:]
    set_process_app_id(COMPANION_APP_ID)

    configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("Workspace Monitor")
    app.setQuitOnLastWindowClosed(False)

    try:
        app.setWindowIcon(make_rafiq_icon())
        ensure_windows_shortcuts()
    except Exception:
        logger.exception("Failed to set app icon")

    # One widget at a time: a second launch (e.g. from a startup shortcut
    # while one is already running) would silently show two overlapping
    # copies, one of which may be running stale code. QLockFile self-heals
    # if the previous owner crashed without releasing the lock.
    status_store.STATUS_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(LOCK_PATH))
    lock.setStaleLockTime(0)  # 0 = a lock from a dead process is always reclaimable
    # A takeover asks for the lock once everything has loaded, further down.
    if not is_takeover and not lock.tryLock(100):
        print("Claude Sessions widget is already running.", file=sys.stderr)
        sys.exit(0)

    # Initialize SQLite memory
    try:
        from companion.brain import memory
        memory.init_db()
    except Exception:
        logger.exception("Memory database init failed; companion memory disabled")

    import queue as _queue
    proactive_queue = _queue.Queue()

    window = MainWindow()
    avatar = AvatarWindow()
    window.set_anchor_avatar(avatar)

    # To-do list: opt-in, and only built when enabled so a disabled config
    # costs nothing and adds no tray clutter.
    todo_enabled = False
    todo_hotkey = None
    try:
        from companion.todo import get_todo_config
        todo_cfg = get_todo_config()
        todo_enabled = todo_cfg["enabled"]
    except Exception:
        todo_cfg = {}
        logger.exception("Reading todo config failed; to-do disabled")
    todo_window = TodoWindow() if todo_enabled else None

    # Skydive desktop co-pilot: lazy-created on first toggle/hotkey so startup stays fast.
    skydive_state = {"enabled": True, "hotkey_spec": "ctrl+alt+k", "bar": None, "hotkey": None}
    try:
        from companion.skydive.vision_llm import load_skydive_config
        sd_cfg = load_skydive_config()
        skydive_state["enabled"] = sd_cfg["enabled"]
        skydive_state["hotkey_spec"] = sd_cfg["hotkey"]
    except Exception:
        logger.exception("Reading skydive config failed; using defaults")

    def toggle_skydive():
        try:
            bar = skydive_state["bar"]
            if bar is None:
                from ui.skydive_bar import SkydiveBar
                bar = SkydiveBar()
                bar.avatar_sync_requested.connect(avatar.set_skydive_status)
                skydive_state["bar"] = bar
            bar.toggle_bar()
        except Exception:
            logger.exception("Toggling Skydive co-pilot failed")

    window.skydive_requested.connect(toggle_skydive)

    icon_ok = make_tray_icon(TRAY_COLOR_OK)
    icon_permission = make_tray_icon(TRAY_COLOR_PERMISSION)

    tray = QSystemTrayIcon(icon_ok, app)
    tray.setToolTip("Workspace Monitor — Active")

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
            "AI Sessions — approval required" if needs_permission else "AI Sessions"
        )

    window.permission_state_changed.connect(sync_tray_icon)

    def show_task_completed(session):
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            logger.debug("Completion beep failed", exc_info=True)

        duration_text = f"{session.turn_duration:.1f}s" if session.turn_duration > 0 else "done"
        task_preview = session.task or session.prompt or "Task finished"
        if len(task_preview) > 120:
            task_preview = task_preview[:117] + "…"

        tray_state["last_completed_pid"] = session.shell_pid

        tool_label = session.tool.capitalize() if session.tool else "AI"
        tray.showMessage(
            f"Session Completed — {session.project}",
            f"Completed in {duration_text} ({tool_label})\n{task_preview}",
            QSystemTrayIcon.Information,
            7000,
        )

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
    window.review_permissions_requested.connect(on_permission_clicked)

    # --- Hydration bottom-corner notification ---
    def _log_water_from_notification():
        from companion.focus_timer import get_focus_timer
        get_focus_timer().log_water(1)

    def _snooze_from_notification(minutes):
        from companion.focus_timer import get_focus_timer
        get_focus_timer().snooze_water_reminder(minutes)

    hydration_toast = HydrationNotification(
        on_log_water=_log_water_from_notification,
        on_snooze=_snooze_from_notification,
    )

    try:
        from companion.focus_timer import get_focus_timer

        def _on_hydration_reminder(water_count, reminder_due):
            if reminder_due:
                hydration_toast.show_reminder(water_count=water_count)
            else:
                hydration_toast.hide()

        get_focus_timer().hydration_updated.connect(_on_hydration_reminder)
    except Exception:
        logger.exception("Hydration notification wiring failed")


    menu = QMenu()
    menu.setStyleSheet(
        "QMenu { background-color: #061a14; color: #d1fae5; border: 1px solid rgba(0, 168, 107, 70); "
        "border-radius: 6px; padding: 4px; } "
        "QMenu::item { padding: 6px 14px; border-radius: 4px; } "
        "QMenu::item:selected { background-color: rgba(0, 168, 107, 45); color: #ffffff; } "
        "QMenu::item:disabled { color: #2c6b55; } "
        "QMenu::separator { height: 1px; background: rgba(0, 168, 107, 35); margin: 4px 6px; }"
    )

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

    def open_mission_control():
        dash_script = Path(__file__).resolve().parent / "companion" / "dashboard" / "app_window.py"
        pythonw_cand = Path(__file__).resolve().parent / ".venv" / "Scripts" / "pythonw.exe"
        if not pythonw_cand.exists():
            pythonw_cand = Path(sys.executable)
        QProcess.startDetached(str(pythonw_cand), [str(dash_script)])

    dashboard_action = QAction(make_icon("console"), "Open Workspace Console")
    dashboard_action.triggered.connect(open_mission_control)
    menu.addAction(dashboard_action)

    if skydive_state["enabled"]:
        skydive_action = QAction(make_icon("assistant"), "Screen Assistant")
        skydive_action.triggered.connect(toggle_skydive)
        menu.addAction(skydive_action)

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

    clear_action = QAction("Clear Finished")
    clear_action.triggered.connect(lambda: (status_store.clear_finished(), window.refresh()))
    menu.addAction(clear_action)

    menu.addSeparator()

    def show_vitals():
        try:
            from companion.health.sensor import health_manager
            card = health_manager.format_summary_card()
            tray.showMessage("Ergonomics Summary", card, QSystemTrayIcon.Information, 8000)
        except Exception:
            logger.exception("Health vitals card failed")

    vitals_action = QAction(make_icon("vitals"), "Ergonomics & Vitals")
    vitals_action.triggered.connect(show_vitals)
    menu.addAction(vitals_action)

    def show_system_vitals():
        try:
            from companion.system_monitor import get_system_monitor
            card = get_system_monitor().format_system_card()
            tray.showMessage("System & GPU Telemetry", card, QSystemTrayIcon.Information, 10000)
        except Exception:
            logger.exception("System vitals card failed")

    sys_vitals_action = QAction(make_icon("system"), "System & GPU Telemetry")
    sys_vitals_action.triggered.connect(show_system_vitals)
    menu.addAction(sys_vitals_action)

    def show_wifi_vitals():
        try:
            from companion.system_monitor import get_system_monitor
            mon = get_system_monitor()
            card = mon.format_wifi_card(run_bandwidth_test=False)
            tray.showMessage("Network Diagnostics", card + "\n(Running bandwidth test in background...)", QSystemTrayIcon.Information, 7000)
            mon.run_speed_test_async()
        except Exception:
            logger.exception("Wi-Fi vitals card failed")

    wifi_vitals_action = QAction(make_icon("wifi"), "Network & Bandwidth Test")
    wifi_vitals_action.triggered.connect(show_wifi_vitals)
    menu.addAction(wifi_vitals_action)

    def show_electricity_vitals():
        try:
            from companion.system_monitor import get_system_monitor
            card = get_system_monitor().format_electricity_card()
            tray.showMessage("Power & Battery Telemetry", card, QSystemTrayIcon.Information, 10000)
        except Exception:
            logger.exception("Electricity vitals card failed")

    elec_vitals_action = QAction(make_icon("power"), "Power & Battery Telemetry")
    elec_vitals_action.triggered.connect(show_electricity_vitals)
    menu.addAction(elec_vitals_action)

    def log_water_tray():
        try:
            from companion.focus_timer import get_focus_timer
            get_focus_timer().log_water(1)
            tray.showMessage("Workspace Monitor", "Hydration intake recorded.", QSystemTrayIcon.Information, 3000)
        except Exception:
            logger.exception("Logging water failed")

    water_action = QAction(make_icon("water"), "Log Hydration")
    water_action.triggered.connect(log_water_tray)
    menu.addAction(water_action)

    def open_openrouter_portal():
        import os
        try:
            os.startfile("https://openrouter.ai/credits")
        except Exception:
            logger.warning("Could not open OpenRouter portal", exc_info=True)

    openrouter_action = QAction(make_icon("credits"), "OpenRouter Credits: ...")
    openrouter_action.triggered.connect(open_openrouter_portal)
    menu.addAction(openrouter_action)

    def open_aicredits_portal():
        import os
        try:
            os.startfile("https://aicredits.in/dashboard")
        except Exception:
            logger.warning("Could not open AICredits dashboard", exc_info=True)

    aicredits_action = QAction(make_icon("credits"), "AICredits: ... ₹")
    aicredits_action.triggered.connect(open_aicredits_portal)
    menu.addAction(aicredits_action)

    # Informational only (disabled): plan usage has no page worth opening.
    quota_action = QAction(make_icon("quota"), "Claude Plan: ...")
    quota_action.setEnabled(False)
    menu.addAction(quota_action)

    antigravity_quota_action = QAction(make_icon("quota"), "Antigravity Plan: ...")
    antigravity_quota_action.setEnabled(False)
    antigravity_quota_action.setVisible(False)
    menu.addAction(antigravity_quota_action)

    if todo_enabled and todo_window is not None:
        menu.addSeparator()

        def show_todo_list():
            todo_window.show_and_raise()

        todo_action = QAction(make_icon("list"), "Task List")
        todo_action.triggered.connect(show_todo_list)
        menu.addAction(todo_action)

        def add_todo_from_tray():
            # Capture with the panel open so the new item is visible immediately.
            todo_window.show_and_raise()
            todo_window.prompt_add()

        add_todo_action = QAction(make_icon("plus"), "Add Task")
        add_todo_action.triggered.connect(add_todo_from_tray)
        menu.addAction(add_todo_action)

    menu.addSeparator()

    # Not "Quit": the keeper would bring him straight back. The switch is in the
    # Console, which can also turn him on again.
    off_action = QAction("Turn Off in Console…")
    off_action.triggered.connect(open_mission_control)
    menu.addAction(off_action)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: toggle_visibility() if reason == QSystemTrayIcon.Trigger else None
    )

    # The windows and imports, which take longest and break most often, are done.
    # What follows needs the lock; if it fails, the old widget takes that back.
    inherited = {}
    if is_takeover:
        preload_services()
        inherited = handover.request_takeover(lock)
        restore_state(inherited, window, avatar)

    tray.show()
    seen_alerts = {kind: set(keys) for kind, keys in inherited.get("seen_alerts", {}).items()}
    start_services(proactive_queue, seen_alerts)

    if todo_enabled and todo_window is not None:
        # Global quick capture: add a task without bringing up any window.
        from ui.hotkey import install_hotkey
        todo_hotkey = install_hotkey(
            app, todo_cfg.get("quick_capture_hotkey", ""), todo_window.prompt_add
        )

    if skydive_state["enabled"] and skydive_state["hotkey_spec"]:
        from ui.hotkey import install_hotkey
        for cand in (skydive_state["hotkey_spec"], "ctrl+alt+k", "ctrl+alt+s"):
            hk = install_hotkey(app, cand, toggle_skydive)
            if hk is not None:
                skydive_state["hotkey"] = hk
                break

    def sync_hide_state():
        toggle_action.setText("Show" if not window.isVisible() else "Hide")
        if not window.isVisible():
            avatar.set_paused(False)
            avatar.set_bubble_visible(True)

    window.hidden_to_tray.connect(sync_hide_state)

    poll_failures = RepeatFailureLogger(logging.getLogger("rafiq.poll"))

    def show_proactive_suggestion(suggestion):
        # Present on the tray exactly like a health alert, so a suggestion is
        # one more system notification rather than a new UI surface. The body
        # already tells the user what to do; the action label is appended so
        # the button-less toast still names the one-click path.
        body = suggestion.body
        if suggestion.action:
            body = f"{body}\n\n→ {suggestion.action[0]}"
        tray.showMessage(
            f"Workspace Monitor — {suggestion.title}",
            body,
            QSystemTrayIcon.Information,
            12000,
        )
        logger.info("Proactive suggestion fired: rule=%s project=%s",
                    suggestion.rule, suggestion.project or "-")

    # session_id -> todo id that was linked to it, so a to-do can be completed
    # when that session ends. Kept across polls (the dict outlives on_poll).
    linked_sessions = {}

    def link_todos_to_sessions(sessions):
        """Annotates sessions with a matching open to-do by project and completes
        the to-do when the session that carried it finishes.

        Read-only against the session list: it only sets a transient attribute
        for the tooltip, so a failure here cannot break session rendering."""
        if todo_window is None:
            return
        try:
            from companion.todo import get_todo_manager
            manager = get_todo_manager()
            open_by_project = {}
            for item in manager.list_todos():
                if item["project"]:
                    open_by_project.setdefault(item["project"].lower(), item)

            live_ids = set()
            for session in sessions:
                live_ids.add(session.session_id)
                match = open_by_project.get((session.project or "").lower())
                if match:
                    session.linked_todo = match["title"]
                    # Remember the pairing so its completion can be attributed.
                    linked_sessions[session.session_id] = match["id"]

            # A linked session that is no longer live means its work ended;
            # close the to-do it was carrying. Guarded so a project with two
            # sessions only completes once.
            for session_id in list(linked_sessions.keys()):
                if session_id not in live_ids:
                    todo_id = linked_sessions.pop(session_id)
                    manager.complete(todo_id)
        except Exception:
            logger.exception("Session/todo linking failed")

    latest = {"sessions": []}

    def on_poll():
        sessions = window.refresh()
        latest["sessions"] = sessions
        link_todos_to_sessions(sessions)
        if avatar_action.isChecked():
            avatar.set_sessions(sessions)

        # Surface at most one proactive suggestion per poll. Drained here, on
        # the GUI thread, because that is where the tray lives.
        try:
            while True:
                suggestion = proactive_queue.get_nowait()
                show_proactive_suggestion(suggestion)
        except _queue.Empty:
            pass
        except Exception as exc:
            poll_failures.failure("proactive poll", exc)

        # Poll developer health sensors
        try:
            from companion.health.sensor import health_manager
            health_alerts = health_manager.update()
            for alert in health_alerts:
                if "Hydration Check" in alert:
                    hydration_toast.show_reminder(
                        water_count=health_manager.ergonomics.water_count,
                        message="Scheduled hydration interval reached.",
                    )
                else:
                    tray.showMessage("Ergonomics Alert", alert, QSystemTrayIcon.Warning, 9000)
            poll_failures.success("health poll")
        except Exception as exc:
            poll_failures.failure("health poll", exc)

        # Update OpenRouter credits in tray menu
        try:
            import openrouter_credits
            cr = openrouter_credits.get_credits()
            if cr.get("status") == "ok":
                openrouter_action.setText(f"OpenRouter: {cr.get('formatted')}")
            elif cr.get("status") == "no_key":
                openrouter_action.setText("OpenRouter: No Key")
            poll_failures.success("OpenRouter poll")
        except Exception as exc:
            poll_failures.failure("OpenRouter poll", exc)

        # Update AICredits balance in tray menu
        try:
            import aicredits_credits
            ac = aicredits_credits.get_credits()
            if ac.get("status") in ("ok", "partial"):
                aicredits_action.setText(f"AICredits: {ac.get('formatted')}")
            elif ac.get("status") == "no_key":
                aicredits_action.setText("AICredits: No Key")
            poll_failures.success("AICredits poll")
        except Exception as exc:
            poll_failures.failure("AICredits poll", exc)

        # Update Claude plan quota in tray menu (hidden when not on a subscription login)
        try:
            import claude_quota
            quota = claude_quota.get_quota()
            if quota.get("status") in ("ok", "error") and quota.get("limits"):
                quota_action.setText(f"Claude Plan: {quota.get('formatted')}")
                quota_action.setVisible(True)
            elif quota.get("status") == "unauthorized":
                quota_action.setText("Claude Plan: re-login required")
                quota_action.setVisible(True)
            else:
                quota_action.setVisible(False)
            poll_failures.success("Claude quota poll")
        except Exception as exc:
            poll_failures.failure("Claude quota poll", exc)

        # Update Antigravity plan quota in tray menu (hidden while Antigravity isn't running)
        try:
            import antigravity_quota
            ag_quota = antigravity_quota.get_quota()
            ag_status = ag_quota.get("status")
            if ag_status in ("ok", "error") and ag_quota.get("models"):
                antigravity_quota_action.setText(f"Antigravity Plan: {ag_quota.get('formatted')}")
                antigravity_quota_action.setVisible(True)
            elif ag_status == "unauthorized":
                antigravity_quota_action.setText("Antigravity Plan: re-auth required")
                antigravity_quota_action.setVisible(True)
            else:
                antigravity_quota_action.setVisible(False)
            poll_failures.success("Antigravity quota poll")
        except Exception as exc:
            poll_failures.failure("Antigravity quota poll", exc)

    # Initial sync
    on_poll()

    timer = QTimer()
    timer.timeout.connect(on_poll)
    timer.start(POLL_INTERVAL_MS)

    # As late as possible: until this one reports, the old one is still standing
    # in the same place.
    if inherited.get("avatar_mode", True):
        avatar.show()
    else:
        avatar_action.setChecked(False)
    if inherited.get("window_visible") and not window.isVisible():
        toggle_visibility()
    if inherited.get("todo_visible") and todo_window is not None:
        todo_window.refresh()
        todo_window.show()
    if inherited.get("water_toast_visible"):
        hydration_toast.show_reminder(water_count=inherited["counters"]["ergonomics"]["water_count"])

    # An update waits for these: it would throw away a click on Approve, or
    # what is being typed or dragged.
    permission_wait = {"since": None}

    def is_busy():
        # From the last poll: this is asked several times a second.
        waiting = any(permission_delivery.is_remotely_answerable(s) for s in latest["sessions"])
        if not waiting:
            permission_wait["since"] = None
        elif permission_wait["since"] is None:
            permission_wait["since"] = time.monotonic()
        # A hook that crashed leaves its request on disk; nobody listens any more.
        elif time.monotonic() - permission_wait["since"] > MAX_PERMISSION_WAIT_SECONDS:
            waiting = False
        popup = _perm_state["popup"]
        bar = skydive_state["bar"]
        return bool(
            waiting
            or (popup is not None and popup.isVisible())
            or (bar is not None and bar.isVisible())
            or (todo_window is not None and todo_window.input_frame.isVisible())
            or app.activeModalWidget() is not None
            or app.activePopupWidget() is not None
            or avatar._is_dragging
        )

    def collect_state():
        return {
            "avatar": avatar.export_position(),
            "avatar_mode": avatar_action.isChecked(),
            "window_visible": window.isVisible(),
            "todo_visible": todo_window is not None and todo_window.isVisible(),
            "water_toast_visible": hydration_toast.isVisible(),
            "token_warned": sorted(window._token_warned),
            "statuses": dict(window._prev_statuses),
            "seen_alerts": {kind: list(keys) for kind, keys in seen_alerts.items()},
            "counters": handover.collect_counters(),
        }

    shown_before = {}

    def let_go():
        # The successor registers the same hotkeys and shows its own icon.
        timer.stop()
        for hotkey in (todo_hotkey, skydive_state["hotkey"]):
            if hotkey is not None:
                hotkey.unregister()
        tray.hide()
        shown_before["window"] = window.isVisible()
        shown_before["todo"] = todo_window is not None and todo_window.isVisible()
        window.hide()
        hydration_toast.hide()
        if todo_window is not None:
            todo_window.hide()
        # Standing still: the successor appears where he was when he let go.
        avatar.set_paused(True)

    def take_back():
        for hotkey in (todo_hotkey, skydive_state["hotkey"]):
            if hotkey is not None:
                hotkey.register()
        tray.show()
        avatar.set_paused(False)
        if shown_before["window"]:
            toggle_visibility()
        if shown_before["todo"]:
            todo_window.show()
        timer.start(POLL_INTERVAL_MS)

    responder = handover.HandoverResponder(
        app, lock, SOURCE_STAMP, is_busy, collect_state, let_go, take_back
    )
    responder.start()
    # From inside the event loop, so everything above has worked: on this word
    # the old widget leaves for good.
    QTimer.singleShot(0, lambda: handover.announce_running(SOURCE_STAMP))

    if todo_hotkey is not None:
        app.aboutToQuit.connect(todo_hotkey.unregister)
    if skydive_state["hotkey"] is not None:
        app.aboutToQuit.connect(skydive_state["hotkey"].unregister)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
