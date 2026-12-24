"""Global hotkey support (Windows only) via RegisterHotKey.

A global hotkey is a system-wide registration, so Qt has no portable API for it;
the widget already talks to Win32 through ctypes for window focusing, so this
follows the same route rather than adding a dependency.

Every failure is swallowed: a hotkey that cannot be registered (another app owns
it, the window handle is not ready) must leave the widget fully working, just
without the shortcut.
"""

import ctypes
import logging
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter

logger = logging.getLogger("rafiq.hotkey")

_NEXT_HOTKEY_ID = 0xB0BA

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

WM_HOTKEY = 0x0312

_MODS = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
}


def parse_hotkey(spec):
    """Turns "ctrl+alt+t" into (modifiers, virtual-key). Returns None if the
    spec is unusable, so a typo in config just disables the shortcut."""
    if not spec or not isinstance(spec, str):
        return None
    mods = 0
    key = ""
    for part in spec.lower().split("+"):
        part = part.strip()
        if not part:
            continue
        if part in _MODS:
            mods |= _MODS[part]
        else:
            key = part
    if not key or mods == 0:
        return None
    if len(key) == 1:
        vk = ord(key.upper())
    else:
        # Named keys we expect to see; anything else is rejected rather than
        # guessed, because a wrong VK silently steals an unrelated key.
        named = {
            "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
            "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79,
            "f11": 0x7A, "f12": 0x7B,
            "space": 0x20, "enter": 0x0D, "tab": 0x09,
        }
        vk = named.get(key)
        if vk is None:
            return None
    return mods, vk


class GlobalHotkey(QAbstractNativeEventFilter):
    """Registers one system-wide hotkey and calls back on the Qt GUI thread.

    The native filter is needed because RegisterHotKey posts WM_HOTKEY to the
    thread message queue, which Qt drains before dispatching - without the
    filter the message never reaches Python."""

    def __init__(self, spec, callback, hwnd=None):
        global _NEXT_HOTKEY_ID
        super().__init__()
        self._callback = callback
        self._registered = False
        self._hotkey_id = _NEXT_HOTKEY_ID
        _NEXT_HOTKEY_ID += 1
        self._hwnd = hwnd
        parsed = parse_hotkey(spec)
        if parsed is None:
            logger.warning("Global hotkey spec %r is invalid; shortcut disabled", spec)
            return
        self._mods, self._vk = parsed
        self._spec = spec
        self.register()

    def register(self):
        try:
            if self._hwnd is None:
                self._hwnd = ctypes.windll.user32.GetActiveWindow()
            user32 = ctypes.windll.user32
            user32.RegisterHotKey.argtypes = [
                wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT
            ]
            user32.RegisterHotKey.restype = wintypes.BOOL
            ok = user32.RegisterHotKey(self._hwnd, self._hotkey_id, self._mods, self._vk)
            if not ok:
                logger.warning("Could not register global hotkey %r (already in use?)", self._spec)
                return
            self._registered = True
        except Exception:
            logger.exception("Global hotkey registration failed")

    def nativeEventFilter(self, event_type, message):
        try:
            if event_type == b"windows_generic_MSG":
                msg = ctypes.cast(
                    int(message), ctypes.POINTER(wintypes.MSG)
                ).contents
                if msg.message == WM_HOTKEY and msg.wParam == self._hotkey_id:
                    self._callback()
        except Exception:
            logger.exception("Global hotkey callback failed")
        # False = keep processing the event normally.
        return False, 0

    def unregister(self):
        if not self._registered:
            return
        try:
            ctypes.windll.user32.UnregisterHotKey(self._hwnd, self._hotkey_id)
        except Exception:
            pass
        self._registered = False


def install_hotkey(app, spec, callback):
    """Registers the hotkey and wires it into the Qt loop. Returns the
    GlobalHotkey (or None) so the caller can keep it alive/unregister on quit."""
    if sys.platform != "win32":
        return None
    try:
        hotkey = GlobalHotkey(spec, callback)
        if not hotkey._registered:
            return None
        app.installNativeEventFilter(hotkey)
        return hotkey
    except Exception:
        logger.exception("Installing global hotkey failed")
        return None
