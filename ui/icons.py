"""Monochrome vector icon and tool-monogram helpers rendered via QPainter."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

_ICON_CACHE: dict[tuple[str, str, int], QIcon] = {}
_MONOGRAM_CACHE: dict[tuple[str, int], QPixmap] = {}

TOOL_MONOGRAMS = {
    "claude": "CL",
    "antigravity": "AG",
    "opencode": "OC",
    "cursor": "CU",
    "windsurf": "WS",
    "aider": "AI",
}


def make_icon(name: str, color: str = "#a7f3d0", size: int = 14) -> QIcon:
    """Renders a crisp monochrome geometric QIcon at 2x DPR for HiDPI clarity."""
    key = (name, color, size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color), 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = float(size)
    m = 1.8

    if name == "quota":
        # Clock / gauge
        p.drawEllipse(QRectF(m, m, s - 2 * m, s - 2 * m))
        cx, cy = s / 2.0, s / 2.0
        p.drawLine(QPointF(cx, cy), QPointF(cx, m + 2.4))
        p.drawLine(QPointF(cx, cy), QPointF(cx + 2.6, cy + 1.4))
    elif name == "credits":
        # Stacked coin / ledger cylinder
        p.drawEllipse(QRectF(m + 0.5, m, s - 2 * m - 1.0, 3.6))
        path = QPainterPath()
        left, right = m + 0.5, s - m - 0.5
        mid_y, bot_y = s / 2.0 + 0.4, s - m - 1.6
        path.moveTo(left, m + 1.8)
        path.lineTo(left, bot_y)
        path.arcTo(QRectF(left, bot_y - 1.8, right - left, 3.6), 180, 180)
        path.lineTo(right, m + 1.8)
        p.drawPath(path)
        arc = QPainterPath()
        arc.moveTo(left, mid_y)
        arc.arcTo(QRectF(left, mid_y - 1.8, right - left, 3.6), 180, 180)
        p.drawPath(arc)
    elif name == "assistant":
        # Screen frame with inner reticle
        rect = QRectF(m, m + 0.8, s - 2 * m, s - 2 * m - 1.6)
        p.drawRoundedRect(rect, 2.0, 2.0)
        cx, cy = s / 2.0, s / 2.0
        p.drawEllipse(QPointF(cx, cy), 1.8, 1.8)
    elif name == "warning":
        # Warning triangle
        path = QPainterPath()
        path.moveTo(s / 2.0, m + 0.2)
        path.lineTo(s - m, s - m - 0.2)
        path.lineTo(m, s - m - 0.2)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(s / 2.0, m + 4.0), QPointF(s / 2.0, s - m - 3.4))
        p.drawPoint(QPointF(s / 2.0, s - m - 1.7))
    elif name == "refresh":
        rect = QRectF(m + 0.5, m + 0.5, s - 2 * m - 1.0, s - 2 * m - 1.0)
        path = QPainterPath()
        path.arcMoveTo(rect, 35)
        path.arcTo(rect, 35, 290)
        p.drawPath(path)
        tip_x, tip_y = s - m - 1.0, m + 2.8
        p.drawLine(QPointF(tip_x, tip_y), QPointF(tip_x - 2.6, tip_y))
        p.drawLine(QPointF(tip_x, tip_y), QPointF(tip_x, tip_y - 2.6))
    elif name == "external":
        box = QRectF(m, m + 2.2, s - 2 * m - 2.2, s - 2 * m - 2.2)
        p.drawRoundedRect(box, 1.5, 1.5)
        ax, ay = s - m, m
        p.drawLine(QPointF(s / 2.0 - 0.5, s / 2.0 + 0.5), QPointF(ax, ay))
        p.drawLine(QPointF(ax, ay), QPointF(ax - 3.2, ay))
        p.drawLine(QPointF(ax, ay), QPointF(ax, ay + 3.2))
    elif name == "key":
        p.drawEllipse(QPointF(m + 2.8, s / 2.0), 2.4, 2.4)
        p.drawLine(QPointF(m + 5.2, s / 2.0), QPointF(s - m, s / 2.0))
        p.drawLine(QPointF(s - m - 0.5, s / 2.0), QPointF(s - m - 0.5, s / 2.0 + 2.2))
        p.drawLine(QPointF(s - m - 2.5, s / 2.0), QPointF(s - m - 2.5, s / 2.0 + 1.8))
    elif name == "console":
        g = 1.6
        half = (s - 2 * m - g) / 2.0
        p.drawRoundedRect(QRectF(m, m, half, half), 1.0, 1.0)
        p.drawRoundedRect(QRectF(m + half + g, m, half, half), 1.0, 1.0)
        p.drawRoundedRect(QRectF(m, m + half + g, half, half), 1.0, 1.0)
        p.drawRoundedRect(QRectF(m + half + g, m + half + g, half, half), 1.0, 1.0)
    elif name == "vitals":
        path = QPainterPath()
        cy = s / 2.0
        path.moveTo(m, cy)
        path.lineTo(m + 2.5, cy)
        path.lineTo(m + 4.2, m + 1.5)
        path.lineTo(s - m - 4.2, s - m - 1.5)
        path.lineTo(s - m - 2.5, cy)
        path.lineTo(s - m, cy)
        p.drawPath(path)
    elif name == "system":
        inner = QRectF(m + 1.6, m + 1.6, s - 2 * (m + 1.6), s - 2 * (m + 1.6))
        p.drawRoundedRect(inner, 1.2, 1.2)
        for off in (0.32, 0.68):
            pos = m + 1.6 + inner.width() * off
            p.drawLine(QPointF(pos, m), QPointF(pos, inner.top()))
            p.drawLine(QPointF(pos, inner.bottom()), QPointF(pos, s - m))
            p.drawLine(QPointF(m, pos), QPointF(inner.left(), pos))
            p.drawLine(QPointF(inner.right(), pos), QPointF(s - m, pos))
    elif name == "wifi":
        cx, by = s / 2.0, s - m - 1.2
        for rad in (2.8, 5.4, 8.0):
            rect = QRectF(cx - rad, by - rad, rad * 2, rad * 2)
            path = QPainterPath()
            path.arcMoveTo(rect, 42)
            path.arcTo(rect, 42, 96)
            p.drawPath(path)
        p.drawPoint(QPointF(cx, by))
    elif name == "power":
        path = QPainterPath()
        cx = s / 2.0
        path.moveTo(cx + 1.0, m)
        path.lineTo(m + 1.8, s / 2.0 + 0.4)
        path.lineTo(cx + 0.4, s / 2.0 + 0.4)
        path.lineTo(cx - 1.0, s - m)
        path.lineTo(s - m - 1.8, s / 2.0 - 0.4)
        path.lineTo(cx - 0.4, s / 2.0 - 0.4)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "water":
        cx = s / 2.0
        path = QPainterPath()
        path.moveTo(cx, m + 0.4)
        path.cubicTo(s - m - 0.4, s * 0.55, s - m - 0.8, s - m, cx, s - m)
        path.cubicTo(m + 0.8, s - m, m + 0.4, s * 0.55, cx, m + 0.4)
        p.drawPath(path)
    elif name == "list":
        box = QRectF(m + 0.4, m + 0.4, s - 2 * m - 0.8, s - 2 * m - 0.8)
        p.drawRoundedRect(box, 1.8, 1.8)
        path = QPainterPath()
        path.moveTo(m + 2.8, s / 2.0 + 0.2)
        path.lineTo(s / 2.0 - 0.4, s - m - 2.6)
        path.lineTo(s - m - 2.4, m + 3.2)
        p.drawPath(path)
    elif name == "plus":
        cx, cy = s / 2.0, s / 2.0
        p.drawLine(QPointF(cx, m + 1.0), QPointF(cx, s - m - 1.0))
        p.drawLine(QPointF(m + 1.0, cy), QPointF(s - m - 1.0, cy))
    elif name == "send":
        # Up arrow: "go" without a word, and it flips meaning to "steer" when
        # the engine is already running.
        cx = s / 2.0
        p.drawLine(QPointF(cx, s - m - 1.2), QPointF(cx, m + 1.4))
        p.drawLine(QPointF(cx, m + 1.4), QPointF(cx - 3.2, m + 4.6))
        p.drawLine(QPointF(cx, m + 1.4), QPointF(cx + 3.2, m + 4.6))
    elif name == "mic":
        cx = s / 2.0
        p.drawRoundedRect(QRectF(cx - 1.9, m, 3.8, 6.6), 1.9, 1.9)
        cradle = QPainterPath()
        cradle.arcMoveTo(QRectF(cx - 3.9, m + 2.2, 7.8, 6.6), 200)
        cradle.arcTo(QRectF(cx - 3.9, m + 2.2, 7.8, 6.6), 200, 140)
        p.drawPath(cradle)
        p.drawLine(QPointF(cx, m + 8.8), QPointF(cx, s - m - 1.0))
        p.drawLine(QPointF(cx - 2.2, s - m - 1.0), QPointF(cx + 2.2, s - m - 1.0))
    elif name == "stop":
        cx, cy = s / 2.0, s / 2.0
        p.drawRoundedRect(QRectF(cx - 3.2, cy - 3.2, 6.4, 6.4), 1.2, 1.2)
    elif name == "play":
        cy = s / 2.0
        path = QPainterPath()
        path.moveTo(m + 2.8, m + 1.6)
        path.lineTo(s - m - 1.4, cy)
        path.lineTo(m + 2.8, s - m - 1.6)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "chevron_down":
        cy = s / 2.0
        path = QPainterPath()
        path.moveTo(m + 1.4, cy - 1.8)
        path.lineTo(s / 2.0, cy + 2.2)
        path.lineTo(s - m - 1.4, cy - 1.8)
        p.drawPath(path)
    elif name == "chevron_right":
        cx = s / 2.0
        path = QPainterPath()
        path.moveTo(cx - 1.8, m + 1.4)
        path.lineTo(cx + 2.2, s / 2.0)
        path.lineTo(cx - 1.8, s - m - 1.4)
        p.drawPath(path)
    elif name == "minus":
        cy = s / 2.0
        p.drawLine(QPointF(m + 1.6, cy), QPointF(s - m - 1.6, cy))
    elif name == "close":
        p.drawLine(QPointF(m + 2.0, m + 2.0), QPointF(s - m - 2.0, s - m - 2.0))
        p.drawLine(QPointF(s - m - 2.0, m + 2.0), QPointF(m + 2.0, s - m - 2.0))
    elif name == "copy":
        back = QRectF(m + 2.6, m + 0.4, s - 2 * m - 3.0, s - 2 * m - 3.0)
        p.drawRoundedRect(back, 1.2, 1.2)
        front = QRectF(m + 0.4, m + 2.6, s - 2 * m - 3.0, s - 2 * m - 3.0)
        p.drawRoundedRect(front, 1.2, 1.2)
    elif name == "focus":
        cx, cy = s / 2.0, s / 2.0
        p.drawEllipse(QRectF(m + 1.6, m + 1.6, s - 2 * (m + 1.6), s - 2 * (m + 1.6)))
        p.drawLine(QPointF(cx, m), QPointF(cx, m + 1.8))
        p.drawLine(QPointF(cx, s - m), QPointF(cx, s - m - 1.8))
        p.drawLine(QPointF(m, cy), QPointF(m + 1.8, cy))
        p.drawLine(QPointF(s - m, cy), QPointF(s - m - 1.8, cy))
    elif name == "density":
        # Stacked horizontal bars: compact / detailed toggle glyph
        p.drawLine(QPointF(m + 0.8, m + 2.2), QPointF(s - m - 0.8, m + 2.2))
        p.drawLine(QPointF(m + 0.8, s / 2.0), QPointF(s - m - 0.8, s / 2.0))
        p.drawLine(QPointF(m + 0.8, s - m - 2.2), QPointF(s - m - 0.8, s - m - 2.2))
    elif name == "arrow_down":
        cx = s / 2.0
        p.drawLine(QPointF(cx, m + 1.2), QPointF(cx, s - m - 1.4))
        p.drawLine(QPointF(cx, s - m - 1.4), QPointF(cx - 3.0, s - m - 4.4))
        p.drawLine(QPointF(cx, s - m - 1.4), QPointF(cx + 3.0, s - m - 4.4))
    else:
        p.drawEllipse(QRectF(m + 1.0, m + 1.0, s - 2 * m - 2.0, s - 2 * m - 2.0))

    p.end()
    icon = QIcon(pm)
    _ICON_CACHE[key] = icon
    return icon


def make_tool_monogram_pixmap(tool_name: str, size: int = 16) -> QPixmap:
    """Uniform monochrome rounded-square monogram badge for tools without an asset PNG."""
    norm = (tool_name or "ai").strip().lower()
    key = (norm, size)
    cached = _MONOGRAM_CACHE.get(key)
    if cached is not None:
        return cached

    letters = TOOL_MONOGRAMS.get(norm) or (norm[:2].upper() if norm else "AI")
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    rect = QRectF(0.5, 0.5, size - 1.0, size - 1.0)
    p.setBrush(QColor("#083329"))
    p.setPen(QPen(QColor("#144636"), 1.0))
    p.drawRoundedRect(rect, 3.5, 3.5)

    font = QFont("Segoe UI", 6, QFont.Bold)
    p.setFont(font)
    p.setPen(QColor("#d1fae5"))
    p.drawText(rect, Qt.AlignCenter, letters)
    p.end()

    _MONOGRAM_CACHE[key] = pm
    return pm
