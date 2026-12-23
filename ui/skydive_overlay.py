"""Full-screen click-through visual annotation overlay for Rafiq Skydive.

Draws malachite green (#00c97f) spotlight boxes, target circles, directional arrows,
numbered step callouts, and an animated ghost cursor/click ripple directly over
any Windows application without stealing focus or intercepting mouse clicks.
"""

from __future__ import annotations

import ctypes
import math
import sys
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from companion.skydive.capture import ScreenGeometry, get_virtual_screen_geometry


SPOTLIGHT = QColor("#00c97f")
SPOTLIGHT_FILL = QColor(0, 201, 127, 38)
MALACHITE_BG = QColor(6, 46, 38, 232)
WHITE = QColor("#ffffff")


class SkydiveOverlay(QWidget):
    """Transparent click-through HUD rendering Skydive annotations & ghost cursor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("skydiveOverlay")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

        self._geometry: ScreenGeometry = get_virtual_screen_geometry()
        self._annotations: List[Dict[str, Any]] = []
        self._cursor_norm: Optional[Tuple[int, int]] = None
        self._ripple_progress: float = 0.0
        self._pulse_phase: float = 0.0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_tick)

        self._fade_timer = QTimer(self)
        self._fade_timer.setSingleShot(True)
        self._fade_timer.timeout.connect(self.clear_annotations)

        self.sync_to_virtual_desktop()

    def sync_to_virtual_desktop(self) -> None:
        self._geometry = get_virtual_screen_geometry()
        try:
            from PySide6.QtGui import QCursor, QGuiApplication

            # Use the single active screen (mixed-DPI multi-monitor spans get clipped by DWM)
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                g = screen.geometry()
                self.setGeometry(g.x(), g.y(), g.width(), g.height())
                return
        except Exception:
            pass
        self.setGeometry(
            self._geometry.left,
            self._geometry.top,
            self._geometry.width,
            self._geometry.height,
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_click_through()

    def _apply_win32_click_through(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000
            user32 = ctypes.windll.user32
            ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongPtrW(
                hwnd,
                GWL_EXSTYLE,
                ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE,
            )
        except Exception:
            pass

    def set_annotations(
        self,
        annotations: List[Dict[str, Any]],
        cursor_norm: Optional[Tuple[int, int]] = None,
        auto_fade_ms: int = 0,
    ) -> None:
        """Updates on-screen highlights and optional ghost cursor."""
        self.sync_to_virtual_desktop()
        self._annotations = list(annotations or [])
        if cursor_norm is not None:
            self._cursor_norm = cursor_norm
            self._ripple_progress = 0.01
        else:
            self._cursor_norm = None

        if self._annotations or self._cursor_norm is not None:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
            self.show()
            if auto_fade_ms > 0:
                self._fade_timer.start(auto_fade_ms)
            else:
                self._fade_timer.stop()
        else:
            self._anim_timer.stop()
            self._fade_timer.stop()
            self.hide()
        self.update()

    def clear_annotations(self) -> None:
        self._annotations = []
        self._cursor_norm = None
        self._ripple_progress = 0.0
        self._anim_timer.stop()
        self._fade_timer.stop()
        self.hide()
        self.update()

    def _on_tick(self) -> None:
        self._pulse_phase = (self._pulse_phase + 0.14) % (2.0 * math.pi)
        if 0.0 < self._ripple_progress < 1.0:
            self._ripple_progress = min(1.0, self._ripple_progress + 0.08)
        self.update()

    def _to_local(self, x_norm: float, y_norm: float) -> Tuple[int, int]:
        lx = int(round((float(x_norm) / 1000.0) * max(1, self.width() - 1)))
        ly = int(round((float(y_norm) / 1000.0) * max(1, self.height() - 1)))
        return lx, ly

    def paintEvent(self, _event) -> None:
        if not self._annotations and self._cursor_norm is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        pulse = 0.5 + 0.5 * math.sin(self._pulse_phase)
        for idx, ann in enumerate(self._annotations, start=1):
            kind = str(ann.get("kind") or "spotlight").lower()
            xn = float(ann.get("x", 500))
            yn = float(ann.get("y", 500))
            wn = max(24.0, float(ann.get("w", 90)))
            hn = max(24.0, float(ann.get("h", 40)))
            label = str(ann.get("label") or "").strip()

            cx, cy = self._to_local(xn, yn)
            lw = max(24, int(round((wn / 1000.0) * max(1, self.width()))))
            lh = max(24, int(round((hn / 1000.0) * max(1, self.height()))))
            rx = cx - lw // 2
            ry = cy - lh // 2
            rw, rh = lw, lh

            pen = QPen(SPOTLIGHT, 2.5 + pulse)
            painter.setPen(pen)

            if kind == "circle":
                rad = max(18.0, min(rw, rh) / 2.0) + pulse * 4.0
                painter.setBrush(SPOTLIGHT_FILL)
                painter.drawEllipse(QPointF(cx, cy), rad, rad)
            elif kind == "arrow":
                start = QPointF(max(20, cx - 90), max(20, cy - 65))
                end = QPointF(cx, cy)
                path = QPainterPath(start)
                path.quadTo(QPointF(cx - 25, cy - 70), end)
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)
                painter.setBrush(SPOTLIGHT)
                painter.drawEllipse(end, 5, 5)
            else:
                painter.setBrush(SPOTLIGHT_FILL)
                painter.drawRoundedRect(QRectF(rx, ry, rw, rh), 10, 10)

            if label or kind == "callout":
                pill_text = f"{idx}. {label}" if label else f"Step {idx}"
                self._draw_callout(painter, cx, max(26, ry - 12), pill_text)

        if self._cursor_norm is not None:
            gx, gy = self._to_local(*self._cursor_norm)
            if 0.0 < self._ripple_progress < 1.0:
                rip_r = 10.0 + self._ripple_progress * 28.0
                rip_col = QColor(0, 201, 127, int(200 * (1.0 - self._ripple_progress)))
                painter.setPen(QPen(rip_col, 2.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(gx, gy), rip_r, rip_r)
            painter.setPen(QPen(WHITE, 2.0))
            painter.setBrush(SPOTLIGHT)
            painter.drawEllipse(QPointF(gx, gy), 7, 7)

        painter.end()

    def _draw_callout(self, painter: QPainter, x: int, y: int, text: str) -> None:
        font = QFont("Segoe UI", 9, QFont.Bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text) + 18
        th = fm.height() + 10
        bx = max(8, min(self.width() - tw - 8, x - tw // 2))
        by = max(8, y - th)
        rect = QRectF(bx, by, tw, th)
        painter.setPen(QPen(SPOTLIGHT, 1.5))
        painter.setBrush(MALACHITE_BG)
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(WHITE)
        painter.drawText(rect, Qt.AlignCenter, text)
