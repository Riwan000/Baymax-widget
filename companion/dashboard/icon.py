"""Rafiq app icon and Windows Taskbar identity / shortcut manager.

The icon is the avatar itself: ui.avatar_portrait supplies the head rendered from
the same 3D model as the widget's frames, so the taskbar shows the same character
the widget walks along it. It used to be a separate hand-drawn head (malachite ring
round a white face with two black eyes), which stopped matching the avatar the
moment the avatar was redesigned into its current rounded-box form.

Written as a multi-size 16..256 ICO so no binary asset needs to be committed,
and configures Windows 10/11 AppUserModelID, per-HWND
IPropertyStore relaunch properties, Win32 HICON class/window handles, and
Start Menu / Desktop / Pinned Taskbar shortcuts (.lnk) so the taskbar always
displays the Rafiq logo whether running, minimized, or pinned while closed.
"""

from pathlib import Path
import struct
import sys
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
ICON_PATH = Path(__file__).resolve().parent.parent / "data" / "rafiq.ico"
# Mission Control draws its own header, so it cannot use the .ico: an <img>
# needs a raster. This is that same head, written beside the icon and inlined
# into the page by server.render_index as a data URI.
HEAD_FACE_PATH = Path(__file__).resolve().parent.parent / "data" / "rafiq-head.png"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

COMPANION_APP_ID = "Rafiq.AI.Companion"
MISSION_CONTROL_APP_ID = "Rafiq.AI.MissionControl"
WORLD_APP_ID = "Rafiq.AI.World"

_CACHED_HICONS = {}


# Fixed animation phase for the icon: frame 0 is the bot standing with its
# screen lit in the idle (non-working) lime. The app icon is a still, so it
# must not be rendered mid-waddle - a tilted pose reads as a crooked logo at
# 16px, where there is no motion to explain the lean.
ICON_AVATAR_STATE = "waddling"
ICON_AVATAR_FRAME = 0


def make_rafiq_pixmap(size=256):
    """The app icon: the avatar's own artwork, centred in a square pixmap."""
    from ui.avatar_portrait import _render_avatar_pixmap

    return _render_avatar_pixmap(
        size, state=ICON_AVATAR_STATE, frame=ICON_AVATAR_FRAME, direction=1
    )


# How much larger the .ico frames are drawn before being averaged down.
_SUPERSAMPLE = 4


def _supersampled_pixmap(size):
    """Renders the avatar at 4x and scales it to exactly `size` pixels.

    The scaling is SmoothTransformation, which is what does the antialiasing
    for the small frames; it is a plain downsample of already-rendered art, so
    it costs one pass per size at icon-build time and never at paint time.
    """
    from PySide6.QtCore import Qt

    big = make_rafiq_pixmap(size * _SUPERSAMPLE)
    return big.scaled(
        size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
    )


def _ico_needs_rebuild(path: Path) -> bool:
    if not path.exists():
        return True
    try:
        data = path.read_bytes()
        if len(data) < 6:
            return True
        reserved, typ, count = struct.unpack_from("<HHH", data, 0)
        if reserved != 0 or typ != 1 or count < len(ICON_SIZES):
            return True
        # The frame count alone is not enough to accept the file. An earlier
        # writer supersampled the art but declared the *unscaled* size in the
        # directory, so every frame said 16x16 while holding a 64x64 PNG. That
        # file passes a count-only check, and Windows then blits 4x-downscaled
        # art - which is exactly the blur this supersampling was added to
        # avoid. Validate the geometry, since the cost of the check is one
        # header parse per frame at startup.
        for i in range(count):
            w, h, _, _, _, _, size, off = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * i
            )
            # 0 means 256 in the ICO directory format.
            declared = (w or 256, h or 256)
            if size < 24 or off + size > len(data):
                return True
            if data[off : off + 8] != b"\x89PNG\r\n\x1a\n":
                return True
            payload = struct.unpack_from(">II", data, off + 16)
            if payload != declared:
                return True
        return False
    except (OSError, struct.error):
        return True


def _head_art_is_newer(path):
    """True when the head artwork changed after the .ico was built from it."""
    from ui.avatar_portrait import HEAD_ART_PATH

    try:
        return HEAD_ART_PATH.stat().st_mtime > path.stat().st_mtime
    except OSError:
        return False


def ensure_head_face(force: bool = False) -> Path:
    """Writes the head-only PNG that Mission Control's header inlines.

    A file rather than a server route on purpose: the dashboard renders from a
    background thread, where QPixmap is not safe to touch, so the art has to be
    rasterised once on the GUI thread at startup. Regenerated whenever the .ico
    is newer, so a redesigned avatar reaches the page the same way it reaches
    the taskbar instead of leaving a stale copy behind.
    """
    if not force:
        try:
            if HEAD_FACE_PATH.stat().st_mtime >= ICON_PATH.stat().st_mtime:
                return HEAD_FACE_PATH
        except OSError:
            pass

    from PySide6.QtGui import QGuiApplication

    QGuiApplication.instance() or QGuiApplication([])  # noqa: B018 - pixmaps need an app
    HEAD_FACE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # 128px for a 34px header slot: the head is drawn once at 4x and averaged
    # down, which keeps the pods' curves smooth on high-DPI displays.
    _supersampled_pixmap(128).save(str(HEAD_FACE_PATH), "PNG")
    return HEAD_FACE_PATH


def ensure_icon(force: bool = False) -> Path:
    """Writes a multi-resolution (16..256) rafiq.ico if missing, malformed or outdated."""
    if not force and not _ico_needs_rebuild(ICON_PATH) and not _head_art_is_newer(ICON_PATH):
        ensure_head_face()
        return ICON_PATH

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841 - pixmaps need an app
    ICON_PATH.parent.mkdir(parents=True, exist_ok=True)

    frames = []
    for sz in ICON_SIZES:
        # Supersample and scale down rather than asking the avatar to draw at
        # 16px directly: QPainter has no stroke hinting here, so the ear pods
        # and the screen bezel alias harshly at the small sizes while a
        # 4x render averaged down stays legible. make_rafiq_pixmap is left
        # returning exact-size art because QIcon needs honest sizes.
        pm = _supersampled_pixmap(sz)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "PNG")
        buf.close()
        frames.append((sz, bytes(ba)))

    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries = []
    blobs = []
    for sz, png_bytes in frames:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        entries.append(
            struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(png_bytes), offset)
        )
        blobs.append(png_bytes)
        offset += len(png_bytes)

    ICON_PATH.write_bytes(header + b"".join(entries) + b"".join(blobs))
    ensure_head_face(force=True)
    return ICON_PATH


def make_rafiq_icon():
    """Returns a QIcon populated with all standard desktop/taskbar icon resolutions."""
    from PySide6.QtGui import QIcon

    ico_path = ensure_icon()
    icon = QIcon(str(ico_path))
    for sz in ICON_SIZES:
        # Sized art, not supersampled: QIcon reports sizes by pixel count and
        # Windows picks the frame to blit by that number, so a 4x pixmap here
        # would advertise "64px" for what should be the 16px icon.
        icon.addPixmap(_supersampled_pixmap(sz))
    return icon


def get_preferred_pythonw() -> Path:
    venv_pythonw = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.exists():
        return venv_pythonw
    exe = Path(sys.executable)
    cand = exe.with_name("pythonw.exe")
    return cand if cand.exists() else exe


def set_process_app_id(app_id: str = COMPANION_APP_ID) -> None:
    """Assigns explicit Windows AppUserModelID before QApplication creation."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


# =============================================================================
# Windows COM / Shell Property Store & Shortcut Helpers (Pure ctypes)
# =============================================================================
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

        @classmethod
        def from_str(cls, guid_str: str) -> "_GUID":
            return cls.from_buffer_copy(uuid.UUID(guid_str).bytes_le)

    class _PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]

    class _PROPVARIANT(ctypes.Structure):
        _fields_ = [
            ("vt", wintypes.USHORT),
            ("wReserved1", wintypes.USHORT),
            ("wReserved2", wintypes.USHORT),
            ("wReserved3", wintypes.USHORT),
            ("pwszVal", ctypes.c_void_p),
            ("pad", ctypes.c_uint64),
        ]

    _CLSID_ShellLink = _GUID.from_str("{00021401-0000-0000-C000-000000000046}")
    _IID_IShellLinkW = _GUID.from_str("{000214F9-0000-0000-C000-000000000046}")
    _IID_IPersistFile = _GUID.from_str("{0000010B-0000-0000-C000-000000000046}")
    _IID_IPropertyStore = _GUID.from_str("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
    _FMTID_AppUserModel = _GUID.from_str("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")

    _PKEY_RelaunchCommand = _PROPERTYKEY(_FMTID_AppUserModel, 2)
    _PKEY_RelaunchIconResource = _PROPERTYKEY(_FMTID_AppUserModel, 3)
    _PKEY_RelaunchDisplayNameResource = _PROPERTYKEY(_FMTID_AppUserModel, 4)
    _PKEY_AppUserModel_ID = _PROPERTYKEY(_FMTID_AppUserModel, 5)
    # Index 6+ of this format ID is unused by Windows, so it round-trips as
    # opaque storage. The icon's fingerprint has to live *inside* the .lnk:
    # deriving it from the file on read made both sides of the staleness
    # comparison come from the same live file, so they always matched and a
    # redesigned icon never triggered a rewrite.
    _PKEY_IconStamp = _PROPERTYKEY(_FMTID_AppUserModel, 6)

    _VT_LPWSTR = 31

    def _vtable_func(obj_ptr, index: int, restype, *argtypes):
        vtable = ctypes.cast(
            obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
        ).contents
        proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return proto(vtable[index])

    def _propstore_set_str(ps_ptr, pkey: "_PROPERTYKEY", value: str) -> None:
        ps_set = _vtable_func(
            ps_ptr,
            6,
            ctypes.c_long,
            ctypes.POINTER(_PROPERTYKEY),
            ctypes.POINTER(_PROPVARIANT),
        )
        buf = ctypes.create_unicode_buffer(value)
        pv = _PROPVARIANT(vt=_VT_LPWSTR, pwszVal=ctypes.addressof(buf))
        ps_set(ps_ptr, ctypes.byref(pkey), ctypes.byref(pv))

    def _propstore_get_str(ps_ptr, pkey: "_PROPERTYKEY") -> str:
        ps_get = _vtable_func(
            ps_ptr,
            5,
            ctypes.c_long,
            ctypes.POINTER(_PROPERTYKEY),
            ctypes.POINTER(_PROPVARIANT),
        )
        pv = _PROPVARIANT()
        hr = ps_get(ps_ptr, ctypes.byref(pkey), ctypes.byref(pv))
        try:
            if hr == 0 and pv.vt == _VT_LPWSTR and pv.pwszVal:
                return ctypes.wstring_at(pv.pwszVal)
            return ""
        finally:
            try:
                ctypes.windll.ole32.PropVariantClear(ctypes.byref(pv))
            except Exception:
                pass


def apply_window_taskbar_identity(
    window,
    app_id: str = COMPANION_APP_ID,
    script_path: Path = None,
    display_name: str = "Rafiq Companion",
) -> None:
    """Applies QIcon, native Win32 HICONs, and HWND IPropertyStore taskbar properties."""
    try:
        window.setWindowIcon(make_rafiq_icon())
    except Exception:
        pass

    if sys.platform != "win32":
        return

    try:
        ico_path = ensure_icon()
        if script_path is None:
            script_path = PROJECT_ROOT / "app.py"
        pythonw = get_preferred_pythonw()
        relaunch_cmd = f'"{pythonw}" "{Path(script_path).resolve()}"'
        icon_resource = f"{ico_path.resolve()},0"

        hwnd = int(window.winId())
        if not hwnd:
            return

        user32 = ctypes.windll.user32
        LR_LOADFROMFILE = 0x0010
        IMAGE_ICON = 1
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34

        for sz, key in ((16, "small"), (48, "big")):
            if key not in _CACHED_HICONS or not _CACHED_HICONS[key]:
                _CACHED_HICONS[key] = user32.LoadImageW(
                    0, str(ico_path), IMAGE_ICON, sz, sz, LR_LOADFROMFILE
                )

        hicon_small = _CACHED_HICONS.get("small")
        hicon_big = _CACHED_HICONS.get("big")

        if hicon_small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
            try:
                user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, hicon_small)
            except Exception:
                pass
        if hicon_big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
            try:
                user32.SetClassLongPtrW(hwnd, GCLP_HICON, hicon_big)
            except Exception:
                pass

        shell32 = ctypes.windll.shell32
        shell32.SHGetPropertyStoreForWindow.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long

        ps = ctypes.c_void_p()
        hr = shell32.SHGetPropertyStoreForWindow(
            hwnd, ctypes.byref(_IID_IPropertyStore), ctypes.byref(ps)
        )
        if hr == 0 and ps.value:
            try:
                _propstore_set_str(ps, _PKEY_AppUserModel_ID, app_id)
                _propstore_set_str(ps, _PKEY_RelaunchCommand, relaunch_cmd)
                _propstore_set_str(ps, _PKEY_RelaunchIconResource, icon_resource)
                _propstore_set_str(ps, _PKEY_RelaunchDisplayNameResource, display_name)
                ps_commit = _vtable_func(ps, 7, ctypes.c_long)
                ps_commit(ps)
            finally:
                ps_release = _vtable_func(ps, 2, ctypes.c_ulong)
                ps_release(ps)
    except Exception:
        pass


def read_windows_shortcut(lnk_path: Path) -> dict:
    """Reads TargetPath, Arguments, IconLocation, and AppUserModelID from a .lnk file."""
    if sys.platform != "win32" or not lnk_path.exists():
        return {}

    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    sl = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(_CLSID_ShellLink),
        None,
        1,
        ctypes.byref(_IID_IShellLinkW),
        ctypes.byref(sl),
    )
    if hr != 0 or not sl.value:
        return {}

    sl_release = _vtable_func(sl, 2, ctypes.c_ulong)
    qi = _vtable_func(
        sl,
        0,
        ctypes.c_long,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    )

    try:
        pf = ctypes.c_void_p()
        if qi(sl, ctypes.byref(_IID_IPersistFile), ctypes.byref(pf)) != 0 or not pf.value:
            return {}
        pf_release = _vtable_func(pf, 2, ctypes.c_ulong)
        try:
            pf_load = _vtable_func(pf, 5, ctypes.c_long, wintypes.LPCWSTR, wintypes.DWORD)
            if pf_load(pf, str(lnk_path), 0) != 0:
                return {}
        finally:
            pf_release(pf)

        get_path = _vtable_func(
            sl, 3, ctypes.c_long, wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
        )
        get_args = _vtable_func(sl, 10, ctypes.c_long, wintypes.LPWSTR, ctypes.c_int)
        get_icon = _vtable_func(
            sl, 16, ctypes.c_long, wintypes.LPWSTR, ctypes.c_int, ctypes.POINTER(ctypes.c_int)
        )

        buf = ctypes.create_unicode_buffer(1024)
        get_path(sl, buf, 1024, None, 0)
        target_path = buf.value

        buf_args = ctypes.create_unicode_buffer(1024)
        get_args(sl, buf_args, 1024)
        arguments = buf_args.value

        buf_icon = ctypes.create_unicode_buffer(1024)
        icon_idx = ctypes.c_int(0)
        get_icon(sl, buf_icon, 1024, ctypes.byref(icon_idx))
        icon_location = buf_icon.value

        aumid = ""
        relaunch_icon = ""
        icon_stamp = ""
        ps = ctypes.c_void_p()
        if qi(sl, ctypes.byref(_IID_IPropertyStore), ctypes.byref(ps)) == 0 and ps.value:
            ps_release = _vtable_func(ps, 2, ctypes.c_ulong)
            try:
                aumid = _propstore_get_str(ps, _PKEY_AppUserModel_ID)
                relaunch_icon = _propstore_get_str(ps, _PKEY_RelaunchIconResource)
                icon_stamp = _propstore_get_str(ps, _PKEY_IconStamp)
            finally:
                ps_release(ps)

        return {
            "target_path": target_path,
            "arguments": arguments,
            "icon_location": icon_location,
            "icon_index": icon_idx.value,
            "aumid": aumid,
            "relaunch_icon": relaunch_icon,
            "icon_stamp": icon_stamp,
        }
    except Exception:
        return {}
    finally:
        sl_release(sl)


def _icon_stamp(icon_path: Path) -> str:
    """Fingerprints the icon file, so a shortcut notices the icon changed.

    Windows bakes the icon *bitmap* into the .lnk when it is written, and keeps
    showing that copy until the shortcut is rewritten - adding it to the shell
    icon cache is not something a new .ico on disk can do by itself. Comparing
    target/args/AUMID alone therefore reported "already current" for a shortcut
    still holding the old artwork, which is why a redesigned icon never reached
    the taskbar. Size + mtime is enough here: the icon is regenerated wholesale
    by ensure_icon, never edited in place.
    """
    try:
        stat = icon_path.stat()
    except OSError:
        return ""
    return f"{stat.st_size}:{int(stat.st_mtime)}"


def write_windows_shortcut(
    lnk_path: Path,
    target_path: Path,
    script_path: Path,
    working_dir: Path,
    icon_path: Path,
    display_name: str,
    app_id: str,
) -> bool:
    """Creates or updates a Windows .lnk shortcut with explicit AppUserModelID and Rafiq icon."""
    if sys.platform != "win32":
        return False

    target_str = str(Path(target_path).resolve())
    script_str = str(Path(script_path).resolve())
    args_str = f'"{script_str}"'
    work_str = str(Path(working_dir).resolve())
    icon_str = str(Path(icon_path).resolve())
    icon_res = f"{icon_str},0"
    relaunch_cmd = f'"{target_str}" "{script_str}"'

    current = read_windows_shortcut(lnk_path)
    if (
        current.get("target_path", "").lower() == target_str.lower()
        and current.get("arguments", "") == args_str
        and current.get("icon_location", "").lower() == icon_str.lower()
        and current.get("aumid", "") == app_id
        and current.get("relaunch_icon", "").lower() == icon_res.lower()
        and current.get("icon_stamp", "") == _icon_stamp(icon_path)
    ):
        return False

    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    sl = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(_CLSID_ShellLink),
        None,
        1,
        ctypes.byref(_IID_IShellLinkW),
        ctypes.byref(sl),
    )
    if hr != 0 or not sl.value:
        return False

    sl_release = _vtable_func(sl, 2, ctypes.c_ulong)
    qi = _vtable_func(
        sl,
        0,
        ctypes.c_long,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    )

    try:
        pf = ctypes.c_void_p()
        if qi(sl, ctypes.byref(_IID_IPersistFile), ctypes.byref(pf)) != 0 or not pf.value:
            return False
        pf_release = _vtable_func(pf, 2, ctypes.c_ulong)

        try:
            set_desc = _vtable_func(sl, 7, ctypes.c_long, wintypes.LPCWSTR)
            set_workdir = _vtable_func(sl, 9, ctypes.c_long, wintypes.LPCWSTR)
            set_args = _vtable_func(sl, 11, ctypes.c_long, wintypes.LPCWSTR)
            set_icon = _vtable_func(sl, 17, ctypes.c_long, wintypes.LPCWSTR, ctypes.c_int)
            set_path = _vtable_func(sl, 20, ctypes.c_long, wintypes.LPCWSTR)

            set_path(sl, target_str)
            set_args(sl, args_str)
            set_workdir(sl, work_str)
            set_icon(sl, icon_str, 0)
            set_desc(sl, display_name)

            ps = ctypes.c_void_p()
            if qi(sl, ctypes.byref(_IID_IPropertyStore), ctypes.byref(ps)) == 0 and ps.value:
                ps_release = _vtable_func(ps, 2, ctypes.c_ulong)
                try:
                    _propstore_set_str(ps, _PKEY_AppUserModel_ID, app_id)
                    _propstore_set_str(ps, _PKEY_RelaunchCommand, relaunch_cmd)
                    _propstore_set_str(ps, _PKEY_RelaunchIconResource, icon_res)
                    _propstore_set_str(ps, _PKEY_RelaunchDisplayNameResource, display_name)
                    _propstore_set_str(ps, _PKEY_IconStamp, _icon_stamp(icon_path))
                    ps_commit = _vtable_func(ps, 7, ctypes.c_long)
                    ps_commit(ps)
                finally:
                    ps_release(ps)

            lnk_path.parent.mkdir(parents=True, exist_ok=True)
            pf_save = _vtable_func(pf, 6, ctypes.c_long, wintypes.LPCWSTR, wintypes.BOOL)
            hr_save = pf_save(pf, str(lnk_path), True)
            return hr_save == 0
        finally:
            pf_release(pf)
    except Exception:
        return False
    finally:
        sl_release(sl)


def notify_shell_icon_change(paths=()) -> None:
    """Flushes Windows Explorer shortcut & taskbar icon cache for updated paths."""
    if sys.platform != "win32":
        return
    try:
        shell32 = ctypes.windll.shell32
        SHCNE_UPDATEITEM = 0x00002000
        SHCNE_UPDATEDIR = 0x00001000
        SHCNE_ASSOCCHANGED = 0x08000000
        SHCNF_IDLIST = 0x0000
        SHCNF_PATHW = 0x0005
        SHCNF_FLUSH = 0x1000

        seen_dirs = set()
        for p in paths:
            p_str = str(Path(p).resolve())
            shell32.SHChangeNotify(
                SHCNE_UPDATEITEM, SHCNF_PATHW | SHCNF_FLUSH, ctypes.c_wchar_p(p_str), None
            )
            parent_str = str(Path(p).resolve().parent)
            if parent_str not in seen_dirs:
                seen_dirs.add(parent_str)
                shell32.SHChangeNotify(
                    SHCNE_UPDATEDIR,
                    SHCNF_PATHW | SHCNF_FLUSH,
                    ctypes.c_wchar_p(parent_str),
                    None,
                )

        shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST | SHCNF_FLUSH, None, None)
    except Exception:
        pass


def ensure_windows_shortcuts(create_desktop: bool = False) -> list:
    """Ensures Start Menu, Desktop, and any Pinned Taskbar shortcuts have Rafiq icon & AUMID."""
    if sys.platform != "win32":
        return []

    import os

    ico_path = ensure_icon()
    pythonw = get_preferred_pythonw()
    # "Rafiq Companion" is the whole assistant, so its shortcuts must start
    # the widget itself. They used to point at the old game window, which meant
    # double-clicking Rafiq Companion never started the tray widget.
    companion_script = PROJECT_ROOT / "app.py"
    mc_script = PROJECT_ROOT / "companion" / "dashboard" / "app_window.py"

    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    start_menu_dir = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    taskbar_dir = (
        appdata
        / "Microsoft"
        / "Internet Explorer"
        / "Quick Launch"
        / "User Pinned"
        / "TaskBar"
    )
    desktop_dir = Path.home() / "Desktop"

    updated = []

    # 1. Start Menu shortcuts (always ensured so Windows Shell resolves AUMID -> rafiq.ico)
    sm_companion = start_menu_dir / "Rafiq Companion.lnk"
    if write_windows_shortcut(
        sm_companion,
        pythonw,
        companion_script,
        PROJECT_ROOT,
        ico_path,
        "Rafiq Companion",
        COMPANION_APP_ID,
    ):
        updated.append(sm_companion)

    sm_mc = start_menu_dir / "Rafiq Mission Control.lnk"
    if (sm_mc.exists() or create_desktop) and write_windows_shortcut(
        sm_mc,
        pythonw,
        mc_script,
        PROJECT_ROOT,
        ico_path,
        "Rafiq Mission Control",
        MISSION_CONTROL_APP_ID,
    ):
        updated.append(sm_mc)

    # 2. Desktop shortcuts (update if present, or create if requested)
    dt_companion = desktop_dir / "Rafiq Companion.lnk"
    if (dt_companion.exists() or create_desktop) and write_windows_shortcut(
        dt_companion,
        pythonw,
        companion_script,
        PROJECT_ROOT,
        ico_path,
        "Rafiq Companion",
        COMPANION_APP_ID,
    ):
        updated.append(dt_companion)

    dt_mc = desktop_dir / "Rafiq Mission Control.lnk"
    if (dt_mc.exists() or create_desktop) and write_windows_shortcut(
        dt_mc,
        pythonw,
        mc_script,
        PROJECT_ROOT,
        ico_path,
        "Rafiq Mission Control",
        MISSION_CONTROL_APP_ID,
    ):
        updated.append(dt_mc)

    # 3. Repair any Pinned Taskbar shortcuts matching Rafiq AUMID or script
    if taskbar_dir.exists():
        for lnk in taskbar_dir.glob("*.lnk"):
            info = read_windows_shortcut(lnk)
            aumid = info.get("aumid", "")
            args = info.get("arguments", "").lower()
            name_lower = lnk.stem.lower()

            if (
                aumid == COMPANION_APP_ID
                or "app.py" in args
                or name_lower == "rafiq companion"
            ):
                if write_windows_shortcut(
                    lnk,
                    pythonw,
                    companion_script,
                    PROJECT_ROOT,
                    ico_path,
                    "Rafiq Companion",
                    COMPANION_APP_ID,
                ):
                    updated.append(lnk)
            elif (
                aumid == MISSION_CONTROL_APP_ID
                or "app_window.py" in args
                or name_lower == "rafiq mission control"
            ):
                if write_windows_shortcut(
                    lnk,
                    pythonw,
                    mc_script,
                    PROJECT_ROOT,
                    ico_path,
                    "Rafiq Mission Control",
                    MISSION_CONTROL_APP_ID,
                ):
                    updated.append(lnk)

    if updated:
        notify_shell_icon_change([ico_path, *updated])

    return updated


if __name__ == "__main__":
    p = ensure_icon(force="--force" in sys.argv)
    print(f"Icon ready at: {p}")
    if "--shortcuts" in sys.argv or "--repair" in sys.argv:
        changed = ensure_windows_shortcuts(create_desktop="--shortcuts" in sys.argv)
        for c in changed:
            print(f"Updated shortcut: {c}")
