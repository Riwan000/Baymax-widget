"""Bottom-corner hydration reminder notification with pixelated water drop and sound.

Displays a frameless, non-focus-stealing toast in the bottom-right corner of the
screen whenever a hydration reminder fires. Uses procedural pixel art and an
in-memory synthesized water-droplet WAV played via winsound so no external image
or audio assets are required.
"""

import io
import logging
import math
import struct
import wave
import winsound

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger("rafiq.hydration")

AUTO_DISMISS_MS = 20000
EDGE_MARGIN_PX = 16
ANIMATION_INTERVAL_MS = 260

# 10x12 pixel-art water droplet sprite. Drawn with antialiasing off at an
# integer pixel scale so edges stay razor-sharp on HiDPI displays.
_DROP_SPRITE = (
    "....OO....",
    "...OBBO...",
    "...OBBO...",
    "..OBBBBO..",
    "..OLBBBO..",
    ".OLWBBBDO.",
    ".OLWBBBDO.",
    ".OLBBBBDO.",
    ".OBBBBBDO.",
    ".OBBBBDDO.",
    "..OBBDDO..",
    "...OOOO...",
)

_DROP_PALETTE = {
    "O": QColor("#00734a"),
    "D": QColor("#00a86b"),
    "B": QColor("#5eead4"),
    "L": QColor("#5eead4"),
    "W": QColor("#ffffff"),
}

# Module-level cache keeps the WAV buffer alive for winsound's SND_ASYNC
# playback; if the bytes object were garbage-collected mid-playback, Windows
# would truncate or corrupt the sound.
_WATER_DROP_WAV_BYTES = None


def build_water_drop_wav(sample_rate=22050):
    """Synthesizes a short, gentle water-droplet chime as PCM WAV bytes.

    Two brief upward frequency-swept sine chirps (approximating Minnaert
    bubble resonance) create a soft "plip-bloop" drop sound at low volume.
    """
    duration_s = 0.145
    num_samples = int(sample_rate * duration_s)
    pcm = bytearray()

    for i in range(num_samples):
        t = i / sample_rate
        sample = 0.0

        # Primary droplet chirp: 520 Hz -> 1320 Hz over 85ms
        if t < 0.085:
            f0, f1, dur = 520.0, 1320.0, 0.085
            phase = 2.0 * math.pi * (f0 * t + 0.5 * (f1 - f0) * (t * t) / dur)
            attack = min(1.0, t / 0.003)
            env = attack * math.exp(-t / 0.022)
            sample += 0.30 * env * (math.sin(phase) + 0.15 * math.sin(2.0 * phase))

        # Soft secondary ripple chirp: 880 Hz -> 1680 Hz starting at 55ms
        if 0.055 <= t < 0.135:
            tau = t - 0.055
            f0, f1, dur = 880.0, 1680.0, 0.080
            phase = 2.0 * math.pi * (f0 * tau + 0.5 * (f1 - f0) * (tau * tau) / dur)
            attack = min(1.0, tau / 0.003)
            env = attack * math.exp(-tau / 0.018)
            sample += 0.16 * env * math.sin(phase)

        clamped = max(-1.0, min(1.0, sample))
        pcm.extend(struct.pack("<h", int(clamped * 32767)))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


def get_water_drop_wav():
    """Returns the cached water-droplet WAV bytes, generating them once."""
    global _WATER_DROP_WAV_BYTES
    if _WATER_DROP_WAV_BYTES is None:
        _WATER_DROP_WAV_BYTES = build_water_drop_wav()
    return _WATER_DROP_WAV_BYTES


def play_water_sound():
    """Plays the small water-droplet notification sound asynchronously."""
    try:
        wav_bytes = get_water_drop_wav()
        winsound.PlaySound(
            wav_bytes,
            winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        return True
    except Exception:
        logger.debug("Water notification sound failed", exc_info=True)
        return False


class PixelDropWidget(QWidget):
    """Crisp, gently bobbing pixel-art water droplet rendered via QPainter."""

    def __init__(self, pixel_size=4, parent=None):
        super().__init__(parent)
        self._ps = max(2, int(pixel_size))
        self._frame = 0
        self.setFixedSize(self._ps * 12, self._ps * 16)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(ANIMATION_INTERVAL_MS)
        self._anim_timer.timeout.connect(self._advance_frame)

    def _advance_frame(self):
        self._frame = (self._frame + 1) % 4
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._anim_timer.stop()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)

        ps = self._ps
        # Subtle 1-pixel bob on frames 1 and 2
        bob_px = -ps if self._frame in (1, 2) else 0
        ox = ps
        oy = ps * 2 + bob_px

        for row_idx, row in enumerate(_DROP_SPRITE):
            for col_idx, ch in enumerate(row):
                color = _DROP_PALETTE.get(ch)
                if color is not None:
                    p.fillRect(ox + col_idx * ps, oy + row_idx * ps, ps, ps, color)

        # Tiny pixel water ripple at the base
        ripple_y = ps * 14
        if self._frame in (0, 3):
            ripple_color = QColor(56, 189, 248, 120)
            p.fillRect(ox + 3 * ps, ripple_y, 4 * ps, ps, ripple_color)
        else:
            ripple_color = QColor(56, 189, 248, 75)
            p.fillRect(ox + 2 * ps, ripple_y, ps, ps, ripple_color)
            p.fillRect(ox + 7 * ps, ripple_y, ps, ps, ripple_color)

        p.end()


class HydrationNotification(QWidget):
    """Frameless bottom-right toast for hydration reminders.

    Uses WindowDoesNotAcceptFocus + WA_ShowWithoutActivating so it appears
    smoothly in the corner without stealing keyboard focus while typing.
    """

    water_logged = Signal()
    snoozed = Signal(int)

    def __init__(self, on_log_water=None, on_snooze=None, parent=None):
        super().__init__(parent)
        self._on_log_water_cb = on_log_water
        self._on_snooze_cb = on_snooze

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(332)

        self._root = QWidget(self)
        self._root.setObjectName("hydrationToastRoot")
        self._root.setStyleSheet("""
            QWidget#hydrationToastRoot {
                background-color: rgba(6, 26, 20, 246);
                border: 1px solid rgba(0, 168, 107, 65);
                border-radius: 8px;
            }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._root)

        row = QHBoxLayout(self._root)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(10)

        self.drop_widget = PixelDropWidget(pixel_size=4, parent=self._root)
        row.addWidget(self.drop_widget, 0, Qt.AlignVCenter)

        content = QVBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(4)

        # Title + close button
        title_row = QHBoxLayout()
        title_row.setSpacing(6)

        self.title_label = QLabel("Hydration Reminder")
        self.title_label.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        self.title_label.setStyleSheet("color: #f0fdf4;")
        title_row.addWidget(self.title_label)
        title_row.addStretch()

        self.close_btn = QPushButton("✕")
        self.close_btn.setFont(QFont("Segoe UI", 9))
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #7fbaa1;
                border: none;
                border-radius: 5px;
            }
            QPushButton:hover {
                background: rgba(0, 168, 107, 36);
                color: #f0fdf4;
            }
        """)
        self.close_btn.clicked.connect(self.hide)
        title_row.addWidget(self.close_btn)
        content.addLayout(title_row)

        self.message_label = QLabel("Scheduled hydration interval reached.")
        self.message_label.setFont(QFont("Segoe UI", 9))
        self.message_label.setStyleSheet("color: #a7f3d0;")
        self.message_label.setWordWrap(True)
        content.addWidget(self.message_label)

        self.progress_label = QLabel("0 / 4 glasses today")
        self.progress_label.setFont(QFont("Segoe UI", 8))
        self.progress_label.setStyleSheet("color: #7fbaa1;")
        content.addWidget(self.progress_label)

        # Action buttons
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 4, 0, 0)
        btn_row.setSpacing(6)

        self.log_btn = QPushButton("Log Intake")
        self.log_btn.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        self.log_btn.setCursor(Qt.PointingHandCursor)
        self.log_btn.setStyleSheet("""
            QPushButton {
                background: #00a86b;
                color: #f0fdf4;
                border: none;
                border-radius: 5px;
                padding: 5px 10px;
            }
            QPushButton:hover {
                background: #00a86b;
                color: #ffffff;
            }
        """)
        self.log_btn.clicked.connect(self._handle_log_water)
        btn_row.addWidget(self.log_btn)

        self.snooze_btn = QPushButton("Snooze 15m")
        self.snooze_btn.setFont(QFont("Segoe UI", 8))
        self.snooze_btn.setCursor(Qt.PointingHandCursor)
        self.snooze_btn.setStyleSheet("""
            QPushButton {
                background: rgba(0, 168, 107, 22);
                color: #a7f3d0;
                border: 1px solid rgba(0, 168, 107, 65);
                border-radius: 5px;
                padding: 5px 9px;
            }
            QPushButton:hover {
                background: rgba(0, 168, 107, 48);
                color: #ffffff;
            }
        """)
        self.snooze_btn.clicked.connect(self._handle_snooze)
        btn_row.addWidget(self.snooze_btn)
        btn_row.addStretch()

        content.addLayout(btn_row)
        row.addLayout(content, 1)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)

    def position_bottom_corner(self, margin=EDGE_MARGIN_PX):
        """Places the toast in the bottom-right corner above the taskbar."""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.adjustSize()
        x = avail.right() - self.width() - margin
        y = avail.bottom() - self.height() - margin
        self.move(max(avail.left(), x), max(avail.top(), y))

    def show_reminder(
        self,
        water_count=0,
        daily_goal=4,
        message="Scheduled hydration interval reached.",
        play_sound=True,
        auto_dismiss_ms=AUTO_DISMISS_MS,
    ):
        """Shows the notification in the bottom-right corner and plays the water chime."""
        self.message_label.setText(message)
        self.progress_label.setText(f"{water_count} / {daily_goal} glasses today")
        self.position_bottom_corner()
        self.show()
        self.raise_()

        if play_sound:
            play_water_sound()

        self._dismiss_timer.stop()
        if auto_dismiss_ms and auto_dismiss_ms > 0:
            self._dismiss_timer.start(auto_dismiss_ms)

    def enterEvent(self, event):
        # Pause auto-dismiss while hovered so the toast does not vanish mid-click.
        self._dismiss_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.isVisible():
            self._dismiss_timer.start(AUTO_DISMISS_MS)
        super().leaveEvent(event)

    def _handle_log_water(self):
        self._dismiss_timer.stop()
        self.hide()
        if self._on_log_water_cb is not None:
            try:
                self._on_log_water_cb()
            except Exception:
                logger.exception("Hydration notification log_water callback failed")
        self.water_logged.emit()

    def _handle_snooze(self):
        self._dismiss_timer.stop()
        self.hide()
        if self._on_snooze_cb is not None:
            try:
                self._on_snooze_cb(15)
            except Exception:
                logger.exception("Hydration notification snooze callback failed")
        self.snoozed.emit(15)
