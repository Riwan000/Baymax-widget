"""Rolling desktop frame ring-buffer, perceptual diffing, and Win32 UI snapshot.

Designed to eliminate the legacy `act -> sleep -> full-PNG -> HTTP POST` loop:
- Frames are scaled to 1280x720 JPEG for fast transport and stored in a ring buffer.
- All coordinates use DPI-independent normalized [0..1000] space mapped against
  the virtual desktop geometry.
- A fast 32x18 grayscale luma thumbnail diff detects UI settling in ~60ms and
  gates idle frames so an open overlay burns zero VLM tokens.
- A fast (<10ms) Win32 foreground + child-control snapshot provides indexed
  elements (#1, #2, ...) alongside the visual frame.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import ctypes
from ctypes import wintypes
import sys
import time
from typing import Callable, List, Optional, Tuple


NORM_MAX = 1000
TARGET_WIDTH = 1280
TARGET_HEIGHT = 720
THUMB_W = 32
THUMB_H = 18
MAX_UI_ELEMENTS = 32

_SKIP_TITLES = frozenset({"rafiq skydive", "ai sessions"})


@dataclass(frozen=True)
class ScreenGeometry:
    """Virtual desktop bounding rectangle in logical/device pixels."""

    left: int = 0
    top: int = 0
    width: int = 1920
    height: int = 1080

    def norm_to_screen(self, x_norm: float, y_norm: float) -> Tuple[int, int]:
        """Maps [0..1000] normalized coordinates to clamped desktop pixel coords."""
        xn = max(0.0, min(float(NORM_MAX), float(x_norm)))
        yn = max(0.0, min(float(NORM_MAX), float(y_norm)))
        px = int(round(self.left + (xn / NORM_MAX) * max(1, self.width - 1)))
        py = int(round(self.top + (yn / NORM_MAX) * max(1, self.height - 1)))
        return px, py

    def screen_to_norm(self, x: float, y: float) -> Tuple[int, int]:
        """Maps desktop pixel coordinates into [0..1000] normalized space."""
        w = max(1, self.width - 1)
        h = max(1, self.height - 1)
        xn = int(round(((float(x) - self.left) / w) * NORM_MAX))
        yn = int(round(((float(y) - self.top) / h) * NORM_MAX))
        return max(0, min(NORM_MAX, xn)), max(0, min(NORM_MAX, yn))

    def norm_rect_to_screen(
        self, x_norm: float, y_norm: float, w_norm: float, h_norm: float
    ) -> Tuple[int, int, int, int]:
        """Maps normalized (x, y, w, h) to screen pixel (x, y, w, h)."""
        x1, y1 = self.norm_to_screen(x_norm, y_norm)
        x2, y2 = self.norm_to_screen(x_norm + w_norm, y_norm + h_norm)
        return x1, y1, max(1, x2 - x1), max(1, y2 - y1)


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def get_active_monitor_geometry(hwnd: int = 0) -> ScreenGeometry:
    """Returns physical pixel geometry of the single monitor hosting hwnd (or cursor)."""
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.MonitorFromWindow.restype = wintypes.HANDLE
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = wintypes.HANDLE
            user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
            user32.GetMonitorInfoW.restype = wintypes.BOOL

            MONITOR_DEFAULTTONEAREST = 2
            target_hwnd = int(hwnd or user32.GetForegroundWindow() or 0)
            if target_hwnd:
                hmon = user32.MonitorFromWindow(wintypes.HWND(target_hwnd), MONITOR_DEFAULTTONEAREST)
            else:
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcMonitor
                    w = int(r.right - r.left)
                    h = int(r.bottom - r.top)
                    if w > 0 and h > 0:
                        return ScreenGeometry(
                            left=int(r.left), top=int(r.top), width=w, height=h
                        )
        except Exception:
            pass
    return get_virtual_screen_geometry()


def get_virtual_screen_geometry() -> ScreenGeometry:
    """Returns the virtual desktop geometry in physical pixels on Windows (matching BitBlt/SendInput)."""
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            SM_XVIRTUALSCREEN = 76
            SM_YVIRTUALSCREEN = 77
            SM_CXVIRTUALSCREEN = 78
            SM_CYVIRTUALSCREEN = 79
            left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
            top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
            width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
            height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
            if width > 0 and height > 0:
                return ScreenGeometry(left=left, top=top, width=width, height=height)
        except Exception:
            pass

    try:
        from PySide6.QtGui import QGuiApplication

        screens = QGuiApplication.screens()
        if screens:
            left = min(s.geometry().x() for s in screens)
            top = min(s.geometry().y() for s in screens)
            right = max(s.geometry().x() + s.geometry().width() for s in screens)
            bottom = max(s.geometry().y() + s.geometry().height() for s in screens)
            return ScreenGeometry(
                left=left,
                top=top,
                width=max(1, right - left),
                height=max(1, bottom - top),
            )
    except Exception:
        pass

    return ScreenGeometry()


@dataclass
class CapturedFrame:
    """One captured desktop frame in the rolling ring-buffer."""

    timestamp: float
    jpeg_bytes: bytes
    thumb_luma: bytes
    geometry: ScreenGeometry
    width: int = TARGET_WIDTH
    height: int = TARGET_HEIGHT


@dataclass
class UIElement:
    """One indexed interactive control in the foreground window."""

    element_id: int
    role: str
    name: str
    x_norm: int
    y_norm: int
    bounds_norm: Tuple[int, int, int, int] = (0, 0, 0, 0)


@dataclass
class ForegroundSnapshot:
    """Lightweight metadata + interactive control map of the active window."""

    hwnd: int = 0
    title: str = ""
    class_name: str = ""
    cursor_norm: Tuple[int, int] = (0, 0)
    elements: List[UIElement] = field(default_factory=list)


def compute_frame_diff(thumb_a: Optional[bytes], thumb_b: Optional[bytes]) -> float:
    """Returns normalized mean absolute luma difference in [0.0, 1.0]."""
    if not thumb_a or not thumb_b:
        return 1.0
    n = min(len(thumb_a), len(thumb_b))
    if n == 0:
        return 1.0
    total = sum(abs(a - b) for a, b in zip(thumb_a[:n], thumb_b[:n]))
    return total / (n * 255.0)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _grab_win32_desktop(
    target_w: int = TARGET_WIDTH,
    target_h: int = TARGET_HEIGHT,
    quality: int = 75,
    hwnd: int = 0,
) -> Optional[CapturedFrame]:
    """Thread-safe Win32 GDI BitBlt + QImage capture of the active monitor."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    geom = get_active_monitor_geometry(hwnd)
    w, h = geom.width, geom.height
    hdc = user32.GetDC(0)
    if not hdc:
        return None
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mem, bmp) if mem and bmp else None
    try:
        if not (mem and bmp):
            return None
        SRCCOPY = 0x00CC0020
        CAPTUREBLT = 0x40000000
        gdi32.BitBlt(mem, 0, 0, w, h, hdc, geom.left, geom.top, SRCCOPY | CAPTUREBLT)

        bi = _BITMAPINFOHEADER(
            ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0
        )
        raw_buf = (ctypes.c_ubyte * (w * h * 4))()
        lines = gdi32.GetDIBits(mem, bmp, 0, h, raw_buf, ctypes.byref(bi), 0)
        if lines == 0:
            return None

        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtGui import QImage

        img = QImage(bytes(raw_buf), w, h, w * 4, QImage.Format_RGB32)
        scaled = img.scaled(
            target_w, target_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
        )
        ba = QByteArray()
        qb = QBuffer(ba)
        qb.open(QIODevice.WriteOnly)
        scaled.save(qb, "JPEG", quality)
        qb.close()

        thumb = img.scaled(
            THUMB_W, THUMB_H, Qt.IgnoreAspectRatio, Qt.FastTransformation
        ).convertToFormat(QImage.Format_Grayscale8)
        ptr = thumb.constBits()
        thumb_bytes = bytes(ptr[: THUMB_W * THUMB_H])

        return CapturedFrame(
            timestamp=time.monotonic(),
            jpeg_bytes=bytes(ba),
            thumb_luma=thumb_bytes,
            geometry=geom,
            width=scaled.width(),
            height=scaled.height(),
        )
    except Exception:
        return None
    finally:
        if old:
            gdi32.SelectObject(mem, old)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem:
            gdi32.DeleteDC(mem)
        user32.ReleaseDC(0, hdc)


def _grab_qt_desktop(
    target_w: int = TARGET_WIDTH,
    target_h: int = TARGET_HEIGHT,
    quality: int = 75,
) -> Optional[CapturedFrame]:
    """Captures the virtual desktop (Win32 BitBlt first, Qt fallback)."""
    win_frame = _grab_win32_desktop(target_w=target_w, target_h=target_h, quality=quality)
    if win_frame is not None:
        return win_frame
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtGui import QGuiApplication, QImage

        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None
        geom = get_virtual_screen_geometry()
        pixmap = screen.grabWindow(
            0, geom.left, geom.top, geom.width, geom.height
        )
        if pixmap.isNull():
            return None

        img = pixmap.toImage()
        scaled = img.scaled(
            target_w,
            target_h,
            Qt.IgnoreAspectRatio,
            Qt.SmoothTransformation,
        )
        buf = QByteArray()
        qbuf = QBuffer(buf)
        qbuf.open(QIODevice.WriteOnly)
        scaled.save(qbuf, "JPEG", quality)
        qbuf.close()
        jpeg_bytes = bytes(buf)

        thumb = img.scaled(
            THUMB_W, THUMB_H, Qt.IgnoreAspectRatio, Qt.FastTransformation
        ).convertToFormat(QImage.Format_Grayscale8)
        ptr = thumb.constBits()
        thumb_bytes = bytes(ptr[: THUMB_W * THUMB_H])

        return CapturedFrame(
            timestamp=time.monotonic(),
            jpeg_bytes=jpeg_bytes,
            thumb_luma=thumb_bytes,
            geometry=geom,
            width=scaled.width(),
            height=scaled.height(),
        )
    except Exception:
        return None


class FrameRingBuffer:
    """Rolling desktop frame buffer with perceptual settle & idle gating."""

    def __init__(
        self,
        maxlen: int = 6,
        capture_fn: Optional[Callable[[], Optional[CapturedFrame]]] = None,
    ):
        self._frames: deque[CapturedFrame] = deque(maxlen=maxlen)
        self._capture_fn = capture_fn or _grab_qt_desktop

    def capture_now(self) -> Optional[CapturedFrame]:
        """Captures a fresh frame and pushes it into the ring buffer."""
        frame = self._capture_fn()
        if frame is not None:
            self._frames.append(frame)
        return frame

    def latest(self) -> Optional[CapturedFrame]:
        """Returns the most recent frame, capturing one if the buffer is empty."""
        if not self._frames:
            return self.capture_now()
        return self._frames[-1]

    def history(self) -> List[CapturedFrame]:
        """Returns a snapshot list of buffered frames (oldest -> newest)."""
        return list(self._frames)

    def has_changed_since(
        self, prev_thumb: Optional[bytes], threshold: float = 0.004
    ) -> Tuple[bool, Optional[CapturedFrame]]:
        """Captures a frame and reports whether it differs perceptually from prev_thumb."""
        frame = self.capture_now()
        if frame is None:
            return False, None
        diff = compute_frame_diff(prev_thumb, frame.thumb_luma)
        return diff >= threshold, frame

    def wait_for_settle(
        self,
        timeout_ms: int = 850,
        poll_ms: int = 60,
        settle_threshold: float = 0.004,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Optional[CapturedFrame]:
        """Polls until consecutive frames stabilize or timeout expires."""
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        prev = self.latest()
        stable_hits = 0
        while time.monotonic() < deadline:
            if cancel_check is not None and cancel_check():
                return prev
            time.sleep(poll_ms / 1000.0)
            curr = self.capture_now()
            if curr is None:
                continue
            if prev is not None:
                diff = compute_frame_diff(prev.thumb_luma, curr.thumb_luma)
                if diff < settle_threshold:
                    stable_hits += 1
                    if stable_hits >= 2:
                        return curr
                else:
                    stable_hits = 0
            prev = curr
        return prev


def _read_window_text(user32, hwnd: int, max_chars: int = 256) -> str:
    buf = ctypes.create_unicode_buffer(max_chars)
    length = user32.GetWindowTextW(hwnd, buf, max_chars)
    return buf.value[:length] if length > 0 else ""


def _read_class_name(user32, hwnd: int, max_chars: int = 128) -> str:
    buf = ctypes.create_unicode_buffer(max_chars)
    length = user32.GetClassNameW(hwnd, buf, max_chars)
    return buf.value[:length] if length > 0 else ""


def _classify_win32_role(class_name: str) -> str:
    cls = class_name.lower()
    if "button" in cls:
        return "Button"
    if "edit" in cls or "richedit" in cls:
        return "Edit"
    if "combobox" in cls:
        return "ComboBox"
    if "listbox" in cls:
        return "ListBox"
    if "tab" in cls:
        return "TabItem"
    if "tree" in cls:
        return "TreeItem"
    return "Control"


def get_foreground_snapshot(
    geometry: Optional[ScreenGeometry] = None,
    max_elements: int = MAX_UI_ELEMENTS,
    preferred_hwnd: int = 0,
) -> ForegroundSnapshot:
    """Reads foreground HWND metadata, real UIAutomation controls, and DWM titlebar buttons."""
    if sys.platform != "win32":
        return ForegroundSnapshot()

    try:
        from companion.skydive.uia_bridge import (
            CONTAINER_CLASS_DENYLIST,
            get_dwm_window_rect,
            get_uia_bridge,
            synthesize_titlebar_controls,
        )

        user32 = ctypes.windll.user32
        hwnd = int(preferred_hwnd or user32.GetForegroundWindow() or 0)
        title = _read_window_text(user32, hwnd) if hwnd else ""
        if title.strip().lower() in _SKIP_TITLES and preferred_hwnd:
            hwnd = int(preferred_hwnd)
            title = _read_window_text(user32, hwnd)
        class_name = _read_class_name(user32, hwnd) if hwnd else ""
        geom = geometry or get_active_monitor_geometry(hwnd)

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        cursor_norm = geom.screen_to_norm(pt.x, pt.y)

        elements: List[UIElement] = []
        if hwnd and max_elements > 0:
            raw_controls = get_uia_bridge().query_controls(hwnd, max_elements=max_elements)
            has_close = False
            for item in raw_controls:
                if len(elements) >= max_elements:
                    break
                name = str(item.get("name") or "").strip()
                role = str(item.get("role") or "Control")
                if name.lower() in CONTAINER_CLASS_DENYLIST:
                    continue
                l_px, t_px, r_px, b_px = (
                    int(item["l"]),
                    int(item["t"]),
                    int(item["r"]),
                    int(item["b"]),
                )
                if "close" in name.lower():
                    has_close = True
                cx = (l_px + r_px) / 2.0
                cy = (t_px + b_px) / 2.0
                xn, yn = geom.screen_to_norm(cx, cy)
                ln, tn = geom.screen_to_norm(l_px, t_px)
                rn, bn = geom.screen_to_norm(r_px, b_px)
                elements.append(
                    UIElement(
                        element_id=len(elements) + 1,
                        role=role,
                        name=name,
                        x_norm=xn,
                        y_norm=yn,
                        bounds_norm=(ln, tn, rn, bn),
                    )
                )

            # Fallback to filtered Win32 child windows if UIA returned nothing
            if not elements:
                WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

                def _enum_child(child_hwnd, _lparam):
                    if len(elements) >= max_elements - 3:
                        return False
                    if not user32.IsWindowVisible(child_hwnd):
                        return True
                    cls = _read_class_name(user32, child_hwnd, 80)
                    if cls.strip().lower() in CONTAINER_CLASS_DENYLIST:
                        return True
                    rect = wintypes.RECT()
                    if not user32.GetWindowRect(child_hwnd, ctypes.byref(rect)):
                        return True
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if w < 6 or h < 6 or (w > geom.width * 0.85 and h > geom.height * 0.70):
                        return True
                    label = _read_window_text(user32, child_hwnd, 120).strip()
                    if not label and "edit" not in cls.lower():
                        return True
                    if label.lower() in CONTAINER_CLASS_DENYLIST:
                        return True
                    cx = rect.left + w / 2.0
                    cy = rect.top + h / 2.0
                    xn, yn = geom.screen_to_norm(cx, cy)
                    l_n, t_n = geom.screen_to_norm(rect.left, rect.top)
                    r_n, b_n = geom.screen_to_norm(rect.right, rect.bottom)
                    elements.append(
                        UIElement(
                            element_id=len(elements) + 1,
                            role=_classify_win32_role(cls),
                            name=label or cls,
                            x_norm=xn,
                            y_norm=yn,
                            bounds_norm=(l_n, t_n, r_n, b_n),
                        )
                    )
                    return True

                cb = WNDENUMPROC(_enum_child)
                user32.EnumChildWindows(hwnd, cb, 0)

            # Always ensure titlebar Close / Maximize / Minimize coordinates exist
            if not has_close:
                win_rect = get_dwm_window_rect(hwnd)
                if win_rect is not None:
                    for tb in synthesize_titlebar_controls(win_rect):
                        if len(elements) >= max_elements:
                            break
                        l_px, t_px, r_px, b_px = (
                            int(tb["l"]),
                            int(tb["t"]),
                            int(tb["r"]),
                            int(tb["b"]),
                        )
                        xn, yn = geom.screen_to_norm((l_px + r_px) / 2.0, (t_px + b_px) / 2.0)
                        ln, tn = geom.screen_to_norm(l_px, t_px)
                        rn, bn = geom.screen_to_norm(r_px, b_px)
                        elements.append(
                            UIElement(
                                element_id=len(elements) + 1,
                                role=str(tb["role"]),
                                name=str(tb["name"]),
                                x_norm=xn,
                                y_norm=yn,
                                bounds_norm=(ln, tn, rn, bn),
                            )
                        )

        return ForegroundSnapshot(
            hwnd=hwnd,
            title=title,
            class_name=class_name,
            cursor_norm=cursor_norm,
            elements=elements,
        )
    except Exception:
        return ForegroundSnapshot()
