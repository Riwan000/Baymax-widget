"""Win32 SendInput actuator + zero-fight physical mouse & double-Esc overrides.

Never uses shell SendKeys (which races focus). All keyboard text goes through
KEYEVENTF_UNICODE via user32.SendInput. While active, OverrideWatchdog polls
physical cursor drift (>28px from last agent move) and double-tap Escape
(<400ms) so the user always retains instant hardware priority.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Callable, List, Optional, Protocol, Tuple


MOUSE_TAKEOVER_DEADZONE_PX = 28.0
DOUBLE_ESC_WINDOW_SECONDS = 0.40
WATCHDOG_POLL_SECONDS = 0.05

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

EXTENDED_VKS = frozenset({0x5B, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x2E})

VK_ESCAPE = 0x1B

VK_MAP = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "super": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


class ActuatorBackend(Protocol):
    """Protocol implemented by Win32Actuator and test doubles."""

    def get_cursor_pos(self) -> Tuple[int, int]: ...
    def move_mouse(self, x: int, y: int) -> None: ...
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None: ...
    def scroll(self, x: int, y: int, delta_y: int) -> None: ...
    def type_text(self, text: str) -> None: ...
    def hotkey(self, keys: List[str]) -> None: ...
    def launch(self, target: str) -> bool: ...
    def close_window(self, target: str) -> bool: ...
    def get_foreground_hwnd(self) -> int: ...


def resolve_vk(key_name: str) -> Optional[int]:
    """Resolves a key name like 'ctrl', 'enter', or 'a' to a Win32 virtual key."""
    if not key_name:
        return None
    k = key_name.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1 and k.isalnum():
        return ord(k.upper())
    return None


class Win32Actuator:
    """Synthesizes mouse & Unicode keyboard events via Win32 SendInput."""

    def __init__(self):
        self._lock = threading.Lock()
        self.last_agent_pos: Optional[Tuple[int, int]] = None
        self.is_synthesizing = False
        self.last_synth_at: float = 0.0

    def get_cursor_pos(self) -> Tuple[int, int]:
        if sys.platform != "win32":
            return (0, 0)
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))

    def get_foreground_hwnd(self) -> int:
        if sys.platform != "win32":
            return 0
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)

    def _send_inputs(self, inputs: List[_INPUT]) -> None:
        if sys.platform != "win32" or not inputs:
            return
        arr = (_INPUT * len(inputs))(*inputs)
        ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))

    def _to_absolute_virtual(self, x: int, y: int) -> Tuple[int, int]:
        user32 = ctypes.windll.user32
        vx = int(user32.GetSystemMetrics(76))
        vy = int(user32.GetSystemMetrics(77))
        vw = max(1, int(user32.GetSystemMetrics(78)))
        vh = max(1, int(user32.GetSystemMetrics(79)))
        ax = int(round(((x - vx) * 65535.0) / max(1, vw - 1)))
        ay = int(round(((y - vy) * 65535.0) / max(1, vh - 1)))
        return max(0, min(65535, ax)), max(0, min(65535, ay))

    def move_mouse(self, x: int, y: int, steps: int = 10) -> None:
        with self._lock:
            self.is_synthesizing = True
            try:
                if sys.platform != "win32":
                    self.last_agent_pos = (int(x), int(y))
                    return
                sx, sy = self.get_cursor_pos()
                steps = max(1, steps)
                for i in range(1, steps + 1):
                    # Ease-out cubic glide for natural, visible cursor motion
                    u = i / steps
                    t = 1.0 - (1.0 - u) ** 3
                    ix = int(round(sx + (x - sx) * t))
                    iy = int(round(sy + (y - sy) * t))
                    self.last_agent_pos = (ix, iy)
                    ax, ay = self._to_absolute_virtual(ix, iy)
                    inp = _INPUT(type=INPUT_MOUSE)
                    inp.union.mi = _MOUSEINPUT(
                        dx=ax,
                        dy=ay,
                        mouseData=0,
                        dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                        time=0,
                        dwExtraInfo=None,
                    )
                    self._send_inputs([inp])
                    if i < steps:
                        time.sleep(0.008)
                self.last_agent_pos = self.get_cursor_pos()
                self.last_synth_at = time.monotonic()
            finally:
                self.is_synthesizing = False

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.move_mouse(x, y)
        with self._lock:
            self.is_synthesizing = True
            try:
                if sys.platform != "win32":
                    return
                down_flag = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
                up_flag = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
                for idx in range(max(1, clicks)):
                    down = _INPUT(type=INPUT_MOUSE)
                    down.union.mi = _MOUSEINPUT(0, 0, 0, down_flag, 0, None)
                    up = _INPUT(type=INPUT_MOUSE)
                    up.union.mi = _MOUSEINPUT(0, 0, 0, up_flag, 0, None)
                    self._send_inputs([down, up])
                    if idx + 1 < clicks:
                        time.sleep(0.04)
            finally:
                self.is_synthesizing = False

    def scroll(self, x: int, y: int, delta_y: int) -> None:
        self.move_mouse(x, y, steps=2)
        with self._lock:
            self.is_synthesizing = True
            try:
                if sys.platform != "win32":
                    return
                inp = _INPUT(type=INPUT_MOUSE)
                inp.union.mi = _MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=int(delta_y) & 0xFFFFFFFF,
                    dwFlags=MOUSEEVENTF_WHEEL,
                    time=0,
                    dwExtraInfo=None,
                )
                self._send_inputs([inp])
            finally:
                self.is_synthesizing = False

    def type_text(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self.is_synthesizing = True
            try:
                if sys.platform != "win32":
                    return
                batch: List[_INPUT] = []
                for ch in text:
                    code = ord(ch)
                    down = _INPUT(type=INPUT_KEYBOARD)
                    down.union.ki = _KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, None)
                    up = _INPUT(type=INPUT_KEYBOARD)
                    up.union.ki = _KEYBDINPUT(
                        0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None
                    )
                    batch.extend([down, up])
                    if len(batch) >= 32:
                        self._send_inputs(batch)
                        batch.clear()
                if batch:
                    self._send_inputs(batch)
            finally:
                self.is_synthesizing = False

    def hotkey(self, keys: List[str]) -> None:
        vks = [resolve_vk(k) for k in keys]
        vks = [vk for vk in vks if vk is not None]
        if not vks:
            return
        with self._lock:
            self.is_synthesizing = True
            try:
                if sys.platform != "win32":
                    return
                downs = []
                ups = []
                for vk in vks:
                    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
                    d = _INPUT(type=INPUT_KEYBOARD)
                    d.union.ki = _KEYBDINPUT(vk, 0, flags, 0, None)
                    downs.append(d)
                for vk in reversed(vks):
                    flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
                    u = _INPUT(type=INPUT_KEYBOARD)
                    u.union.ki = _KEYBDINPUT(vk, 0, flags, 0, None)
                    ups.append(u)
                self._send_inputs(downs + ups)
            finally:
                self.is_synthesizing = False

    def launch(self, target: str) -> bool:
        """Opens a safe URL, Start Menu shortcut, or Windows app via Start search."""
        raw = (target or "").strip()
        if not raw:
            return False
        low = raw.lower()

        if low.startswith(("https://", "http://", "ms-settings:")):
            if sys.platform == "win32":
                os.startfile(raw)
                return True
            return False

        # Known quick targets
        if "excalidraw" in low:
            try:
                from companion import config as user_config
                cfg = user_config.load_raw_config()
                ex_path = str(cfg.get("excalidraw_path") or "").strip()
                if ex_path and Path(ex_path).exists() and sys.platform == "win32":
                    os.startfile(ex_path)
                    return True
            except Exception:
                pass
            if sys.platform == "win32":
                os.startfile("https://excalidraw.com")
                return True
            return False

        known = {
            "claude": "claude-desktop.exe",
            "settings": "ms-settings:",
            "notepad": "notepad.exe",
            "calculator": "calc.exe",
            "calc": "calc.exe",
            "explorer": "explorer.exe",
            "file explorer": "explorer.exe",
        }
        if low in known and sys.platform == "win32":
            target_exe = known[low]
            if target_exe == "claude-desktop.exe":
                win_app = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / target_exe
                if win_app.exists():
                    os.startfile(str(win_app))
                    return True
                os.startfile("https://claude.ai")
                return True
            os.startfile(target_exe)
            return True

        # Search WindowsApps & Start Menu .lnk shortcuts
        if sys.platform == "win32":
            win_apps = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps"
            if win_apps.is_dir():
                for exe in win_apps.glob("*.exe"):
                    if low in exe.stem.lower():
                        os.startfile(str(exe))
                        return True
            roots = [
                Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
                Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            ]
            for root in roots:
                if not root.is_dir():
                    continue
                for lnk in root.rglob("*.lnk"):
                    if low in lnk.stem.lower():
                        os.startfile(str(lnk))
                        return True

        # Fallback: Win key -> type app name -> Enter
        self.hotkey(["win"])
        time.sleep(0.25)
        self.type_text(raw)
        time.sleep(0.15)
        self.hotkey(["enter"])
        return True

    def close_window(self, target: str) -> bool:
        """Gracefully closes a matching visible window (or active window) via WM_CLOSE."""
        if sys.platform != "win32":
            return False
        user32 = ctypes.windll.user32
        WM_CLOSE = 0x0010
        raw = (target or "").strip().lower()
        aliases = {
            "cmd": ("cmd", "command prompt"),
            "command prompt": ("cmd", "command prompt"),
            "terminal": ("terminal", "powershell", "cmd", "git"),
            "this window": (),
            "window": (),
            "current window": (),
        }
        needles = aliases.get(raw, (raw,) if raw else ())

        if not needles:
            hwnd = int(user32.GetForegroundWindow() or 0)
            if hwnd:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                return True
            return False

        matched = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(256)
            length = user32.GetWindowTextW(hwnd, buf, 256)
            title = buf.value[:length].strip() if length > 0 else ""
            if not title or title in ("Rafiq Skydive", "AI Sessions"):
                return True
            low_title = title.lower()
            if any(n in low_title for n in needles):
                matched.append(int(hwnd))
                return False
            return True

        user32.EnumWindows(WNDENUMPROC(_enum), 0)
        if matched:
            user32.PostMessageW(matched[0], WM_CLOSE, 0, 0)
            return True
        return False


class DoubleEscDetector:
    """Tracks rising-edge Escape presses and triggers on double-tap (<400ms)."""

    def __init__(self, window_seconds: float = DOUBLE_ESC_WINDOW_SECONDS):
        self._window = window_seconds
        self._was_down = False
        self._last_press_at: Optional[float] = None

    def update(self, is_down: bool, now: Optional[float] = None) -> bool:
        """Returns True only on the second Escape press inside the window."""
        ts = time.monotonic() if now is None else now
        rising = is_down and not self._was_down
        self._was_down = is_down
        if not rising:
            return False
        if self._last_press_at is not None and (ts - self._last_press_at) <= self._window:
            self._last_press_at = None
            return True
        self._last_press_at = ts
        return False


def has_physical_mouse_drift(
    last_agent_pos: Optional[Tuple[int, int]],
    current_pos: Tuple[int, int],
    deadzone_px: float = MOUSE_TAKEOVER_DEADZONE_PX,
) -> bool:
    """True when the physical cursor moved beyond deadzone from agent's last point."""
    if last_agent_pos is None:
        return False
    dx = current_pos[0] - last_agent_pos[0]
    dy = current_pos[1] - last_agent_pos[1]
    return math.hypot(dx, dy) > deadzone_px


class OverrideWatchdog:
    """Background 50ms monitor for physical mouse takeover and double-tap Escape."""

    def __init__(
        self,
        actuator: Win32Actuator,
        on_mouse_takeover: Callable[[], None],
        on_kill_switch: Callable[[], None],
        poll_seconds: float = WATCHDOG_POLL_SECONDS,
    ):
        self._actuator = actuator
        self._on_mouse_takeover = on_mouse_takeover
        self._on_kill_switch = on_kill_switch
        self._poll = poll_seconds
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._esc_detector = DoubleEscDetector()
        self._armed = False

    def start(self, armed: bool = True) -> None:
        """Starts polling; armed=True enables physical mouse takeover checks."""
        self._armed = armed
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="SkydiveOverrideWatchdog"
        )
        self._thread.start()

    def set_armed(self, armed: bool) -> None:
        self._armed = armed

    def stop(self) -> None:
        self._stop_event.set()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                if sys.platform == "win32":
                    esc_down = bool(
                        ctypes.windll.user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000
                    )
                    if self._esc_detector.update(esc_down):
                        self._on_kill_switch()
                        return

                if self._armed and not self._actuator.is_synthesizing:
                    if (time.monotonic() - self._actuator.last_synth_at) > 0.15:
                        curr = self._actuator.get_cursor_pos()
                        if has_physical_mouse_drift(self._actuator.last_agent_pos, curr):
                            self._on_mouse_takeover()
                            return
            except Exception:
                pass
            self._stop_event.wait(self._poll)
