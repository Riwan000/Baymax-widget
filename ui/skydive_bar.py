"""Floating spotlight command pill for Rafiq Skydive.

Matches ui/style.qss (malachite green). Supports:
- Text prompt + Enter to start (or steer mid-flight if already running)
- Push-to-talk mic and Run/Steer/Stop/Resume as icons inside the prompt field
- Guide / Act mode and Default / Fastest speed live in the right-click menu
- Inline high-stakes confirmation banner (Approve / Cancel)
"""

from __future__ import annotations

import ctypes
from pathlib import Path
import sys
from typing import Optional

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from companion.skydive.engine import (
    SkydiveEngine,
    SkydiveMode,
    SkydiveState,
    SkydiveStatusEvent,
    SpeedTier,
)
from companion.skydive.voice import VoiceListener
from ui.icons import make_icon
from ui.main_window import DragHeader
from ui.skydive_overlay import SkydiveOverlay


STYLE_PATH = Path(__file__).with_name("style.qss")


class SkydiveBar(QWidget):
    """Always-on-top floating command bar driving SkydiveEngine + SkydiveOverlay."""

    status_received = Signal(object)  # marshals worker thread events onto GUI thread
    voice_text_ready = Signal(str)
    voice_failed = Signal(str)
    avatar_sync_requested = Signal(bool, str, bool)  # (active, text, awaiting_confirm)

    def __init__(
        self,
        engine: Optional[SkydiveEngine] = None,
        overlay: Optional[SkydiveOverlay] = None,
        voice: Optional[VoiceListener] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.engine = engine or SkydiveEngine()
        self.overlay = overlay or SkydiveOverlay()
        self.voice = voice or VoiceListener()

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(540)
        self._drag_offset = None
        self._prev_target_hwnd = 0
        self._pause_last_cursor = None
        self._pause_still_ticks = 0
        self._auto_resume_timer = QTimer(self)
        self._auto_resume_timer.setInterval(250)
        self._auto_resume_timer.timeout.connect(self._check_auto_resume)

        self._build_ui()
        if STYLE_PATH.exists():
            self.setStyleSheet(STYLE_PATH.read_text(encoding="utf-8"))

        self.status_received.connect(self._apply_status_event)
        self.voice_text_ready.connect(self._on_voice_text)
        self.voice_failed.connect(self._on_voice_error)
        self.engine.set_on_status(lambda ev: self.status_received.emit(ev))
        self._position_near_top()

    def _build_ui(self) -> None:
        root = QFrame(self)
        root.setObjectName("root")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)

        # Header row: a bare drag strip with only the hide button. The bar is a
        # single input field now, so a title, state pill and model badge would
        # only be chrome to read past.
        header = DragHeader(self)
        header.setObjectName("header")
        header.setMinimumHeight(16)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(0, 0, 0, 0)
        h_layout.setSpacing(6)
        h_layout.addStretch(1)

        hide_btn = QPushButton("\u2013")
        hide_btn.setObjectName("hideButton")
        hide_btn.setFixedSize(22, 22)
        hide_btn.setCursor(Qt.PointingHandCursor)
        hide_btn.clicked.connect(self.hide_bar)
        h_layout.addWidget(hide_btn)

        layout.addWidget(header)

        # Prompt field. The action buttons are laid out inside this frame rather
        # than beside the text box, so the whole bar reads as one input field.
        self.prompt_frame = QFrame()
        self.prompt_frame.setObjectName("skydivePromptFrame")
        field_layout = QHBoxLayout(self.prompt_frame)
        field_layout.setContentsMargins(10, 2, 4, 2)
        field_layout.setSpacing(2)

        self.prompt_input = QLineEdit()
        self.prompt_input.setObjectName("skydivePrompt")
        self.prompt_input.setPlaceholderText("Enter an on-screen instruction or query…")
        self.prompt_input.returnPressed.connect(self._on_submit)
        self.prompt_input.installEventFilter(self)
        field_layout.addWidget(self.prompt_input, 1)

        self.mic_btn = self._field_button("mic", "Push-to-talk voice command")
        self.mic_btn.clicked.connect(self._on_mic_clicked)
        self.run_btn = self._field_button("send", "Run (Enter)")
        self.run_btn.clicked.connect(self._on_submit)
        self.stop_btn = self._field_button("stop", "Stop task (or press Esc twice)")
        self.stop_btn.clicked.connect(self._on_stop)
        self.stop_btn.setVisible(False)
        self.resume_btn = self._field_button("play", "Resume paused task")
        self.resume_btn.clicked.connect(self._on_resume)
        self.resume_btn.setVisible(False)
        for btn in (self.mic_btn, self.run_btn, self.stop_btn, self.resume_btn):
            field_layout.addWidget(btn)

        layout.addWidget(self.prompt_frame)

        # Status line
        self.status_label = QLabel("Ready. Esc twice to abort.")
        self.status_label.setObjectName("skydiveStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # High-stakes confirmation banner (hidden unless AWAITING_CONFIRM)
        self.confirm_box = QFrame()
        self.confirm_box.setObjectName("skydiveConfirmBox")
        c_layout = QHBoxLayout(self.confirm_box)
        c_layout.setContentsMargins(10, 8, 10, 8)
        c_layout.setSpacing(8)

        self.confirm_label = QLabel("")
        self.confirm_label.setObjectName("skydiveConfirmLabel")
        self.confirm_label.setWordWrap(True)
        c_layout.addWidget(self.confirm_label, 1)

        self.approve_btn = QPushButton("Approve")
        self.approve_btn.setObjectName("skydiveApproveBtn")
        self.approve_btn.setCursor(Qt.PointingHandCursor)
        self.approve_btn.clicked.connect(lambda: self.engine.resolve_confirmation(True))
        c_layout.addWidget(self.approve_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("skydiveCancelBtn")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.clicked.connect(lambda: self.engine.resolve_confirmation(False))
        c_layout.addWidget(self.cancel_btn)

        self.confirm_box.setVisible(False)
        layout.addWidget(self.confirm_box)

        # Guide/Act and Default/Fastest used to be two visible pills. They live
        # here instead: the mode still matters, it just does not need to sit in
        # the user's eyeline on every task.
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)

    def _field_button(self, icon_name, tooltip):
        btn = QPushButton()
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.setFixedSize(22, 22)
        btn.setIconSize(QSize(13, 13))
        btn.setIcon(make_icon(icon_name, "#a7f3d0", 13))
        btn.setProperty("fieldIcon", icon_name)
        return btn

    def _set_button_icon(self, btn, icon_name, color):
        btn.setIcon(make_icon(icon_name, color, 13))

    def eventFilter(self, obj, event):
        # Qt stylesheets cannot select a parent because a child has focus, so
        # the prompt frame's focus ring is driven by this property instead.
        if obj is self.prompt_input and event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.prompt_frame.setProperty("focused", event.type() == QEvent.FocusIn)
            self.prompt_frame.style().unpolish(self.prompt_frame)
            self.prompt_frame.style().polish(self.prompt_frame)
        return super().eventFilter(obj, event)

    def _show_menu(self, pos):
        menu = QMenu(self)
        act_action = menu.addAction("Act mode (live control)")
        act_action.setCheckable(True)
        act_action.setChecked(self.engine.mode == SkydiveMode.ACT)
        fast_action = menu.addAction("Fastest speed")
        fast_action.setCheckable(True)
        fast_action.setChecked(self.engine.speed_tier == SpeedTier.FASTEST)
        menu.addSeparator()
        stop_action = menu.addAction("Stop task")
        stop_action.setEnabled(self.engine.state != SkydiveState.IDLE)
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen is act_action:
            self._toggle_mode()
        elif chosen is fast_action:
            self._toggle_tier()
        elif chosen is stop_action:
            self._on_stop()

    def _position_near_top(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        x = avail.x() + max(0, (avail.width() - self.width()) // 2)
        y = avail.y() + 28
        self.move(x, y)

    def toggle_bar(self) -> None:
        if self.isVisible():
            self.hide_bar()
        else:
            self.show_and_focus()

    def show_and_focus(self) -> None:
        if sys.platform == "win32":
            try:
                fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                if fg and fg != int(self.winId()):
                    self._prev_target_hwnd = fg
            except Exception:
                pass
        self._position_near_top()
        self.show()
        self.raise_()
        self.activateWindow()
        self.prompt_input.setFocus()

    def hide_bar(self) -> None:
        self.overlay.clear_annotations()
        self.hide()

    def _toggle_mode(self) -> None:
        new_mode = (
            SkydiveMode.ACT
            if self.engine.mode == SkydiveMode.GUIDE
            else SkydiveMode.GUIDE
        )
        self.engine.set_mode(new_mode)

    def _toggle_tier(self) -> None:
        new_tier = (
            SpeedTier.FASTEST
            if self.engine.speed_tier == SpeedTier.DEFAULT
            else SpeedTier.DEFAULT
        )
        self.engine.set_speed_tier(new_tier)

    def _on_submit(self) -> None:
        text = self.prompt_input.text().strip()
        if not text:
            return
        self.prompt_input.clear()
        if sys.platform == "win32" and self._prev_target_hwnd:
            try:
                ctypes.windll.user32.SetForegroundWindow(self._prev_target_hwnd)
            except Exception:
                pass
        if self.engine.state == SkydiveState.RUNNING:
            self.engine.steer(text)
        else:
            self.engine.start_task(text, target_hwnd=self._prev_target_hwnd)

    def _on_stop(self) -> None:
        self._auto_resume_timer.stop()
        self.voice.cancel()
        self.engine.stop("Stopped by user.")
        self.overlay.clear_annotations()

    def _on_resume(self) -> None:
        self._auto_resume_timer.stop()
        self.engine.resume()

    def _check_auto_resume(self) -> None:
        if self.engine.state != SkydiveState.PAUSED_BY_USER:
            self._auto_resume_timer.stop()
            return
        pos = QCursor.pos()
        if self._pause_last_cursor is not None:
            dx = abs(pos.x() - self._pause_last_cursor.x())
            dy = abs(pos.y() - self._pause_last_cursor.y())
            if dx <= 6 and dy <= 6:
                self._pause_still_ticks += 1
            else:
                self._pause_still_ticks = 0
        self._pause_last_cursor = pos
        if self._pause_still_ticks >= 8:  # 8 * 250ms = 2.0s mouse settled
            self._auto_resume_timer.stop()
            self.engine.resume()

    def _set_mic_listening(self, listening) -> None:
        # The mic has no text label any more, so "listening" has to show as a
        # colour change plus the pulsing property the stylesheet keys off.
        self._set_button_icon(self.mic_btn, "mic", "#fde047" if listening else "#a7f3d0")
        self.mic_btn.setProperty("listening", listening)
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)

    def _on_mic_clicked(self) -> None:
        if self.voice.is_listening():
            self.voice.cancel()
            self._set_mic_listening(False)
            return
        self._set_mic_listening(True)
        self.voice.start_once(
            on_result=lambda txt: self.voice_text_ready.emit(txt),
            on_error=lambda err: self.voice_failed.emit(err),
        )

    def _on_voice_text(self, text: str) -> None:
        self._set_mic_listening(False)
        if not text:
            self.status_label.setText("Did not catch speech — try typing or speaking again.")
            return
        self.prompt_input.setText(text)
        self._on_submit()

    def _on_voice_error(self, err: str) -> None:
        self._set_mic_listening(False)
        self.status_label.setText(f"Voice unavailable: {err}")

    def _apply_status_event(self, ev: SkydiveStatusEvent) -> None:
        running = ev.state in (SkydiveState.RUNNING, SkydiveState.AWAITING_CONFIRM)
        paused = ev.state == SkydiveState.PAUSED_BY_USER
        self.stop_btn.setVisible(running or paused)
        self.resume_btn.setVisible(paused)
        steering = ev.state == SkydiveState.RUNNING
        self.run_btn.setToolTip("Steer running task (Enter)" if steering else "Run (Enter)")
        if bool(self.run_btn.property("steering")) != steering:
            self.run_btn.setProperty("steering", steering)
            self.run_btn.style().unpolish(self.run_btn)
            self.run_btn.style().polish(self.run_btn)
        if paused:
            self._pause_last_cursor = QCursor.pos()
            self._pause_still_ticks = 0
            if not self._auto_resume_timer.isActive():
                self._auto_resume_timer.start()
        else:
            self._auto_resume_timer.stop()

        if ev.message:
            self.status_label.setText(ev.message)

        if ev.state == SkydiveState.AWAITING_CONFIRM and ev.pending_confirm is not None:
            self.confirm_label.setText(ev.pending_confirm.reason)
            self.confirm_box.setVisible(True)
        else:
            self.confirm_box.setVisible(False)

        fade_ms = 5000 if ev.state == SkydiveState.DONE else 0
        self.overlay.set_annotations(
            ev.annotations, cursor_norm=ev.cursor_norm, auto_fade_ms=fade_ms
        )
        self.avatar_sync_requested.emit(
            running,
            ev.message,
            ev.state == SkydiveState.AWAITING_CONFIRM,
        )
