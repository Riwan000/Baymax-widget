"""Baymax app icon, drawn procedurally so no binary asset needs to be committed."""

from pathlib import Path

ICON_PATH = Path(__file__).resolve().parent.parent / "data" / "baymax.ico"


def make_baymax_pixmap(size=256):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 256.0

    # Malachite ring + white face
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#00a86b"))
    p.drawEllipse(QRectF(4 * s, 4 * s, 248 * s, 248 * s))
    p.setBrush(QColor("#ffffff"))
    p.drawEllipse(QRectF(20 * s, 20 * s, 216 * s, 216 * s))

    # Baymax eyes joined by a line
    ink = QColor("#0b1220")
    p.setBrush(ink)
    p.drawEllipse(QRectF(64 * s, 110 * s, 36 * s, 36 * s))
    p.drawEllipse(QRectF(156 * s, 110 * s, 36 * s, 36 * s))
    p.setPen(QPen(ink, 9 * s))
    p.drawLine(int(96 * s), int(128 * s), int(160 * s), int(128 * s))
    p.end()
    return pm


def ensure_icon():
    """Writes baymax.ico (multi-size) if missing and returns its path."""
    if ICON_PATH.exists():
        return ICON_PATH
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841 - pixmaps need an app
    ICON_PATH.parent.mkdir(parents=True, exist_ok=True)
    make_baymax_pixmap(256).save(str(ICON_PATH), "ICO")
    return ICON_PATH


if __name__ == "__main__":
    p = ensure_icon()
    print(f"Icon ready at: {p}")

