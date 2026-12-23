"""Persistent warm Windows UIAutomation bridge + DWM window-control synthesis.

Why this exists:
Legacy Win32 EnumChildWindows only sees outer container HWNDs on modern Windows
11 apps (e.g. 'DesktopWindowXamlSource' in Windows Terminal, or
'Chrome_RenderWidgetHostHWND' in Electron/Chrome), which caused blind center
clicks. Windows UIAutomation exposes the real semantic controls (Buttons, Tabs,
Close/Minimize/Maximize, Inputs, Links, MenuItems) with exact screen bounds.

To avoid a 400ms PowerShell startup penalty on every step and keep zero pip
dependencies, UIABridge lazily keeps one hidden PowerShell UIAutomation worker
warm and queries it over stdin/stdout JSON in ~25-45ms, with a strict timeout
and instant DWM titlebar fallback so it never blocks or crashes.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import subprocess
import sys
import threading
from typing import Dict, List, Optional, Tuple


CONTAINER_CLASS_DENYLIST = frozenset(
    {
        "desktopwindowxamlsource",
        "chrome_renderwidgethosthwnd",
        "intermediate d3d window",
        "windows.ui.core.corewindow",
        " windows.ui.input.inputsite.windowclass",
        "windows.ui.input.inputsite.windowclass",
        "applicationframeinputSinkwindow",
        "applicationframeinputsinkwindow",
    }
)

_UIA_WORKER_PS1 = r"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class RafiqAccWake {
    [DllImport("user32.dll")]
    public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("oleacc.dll")]
    public static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint dwId, ref Guid riid, [MarshalAs(UnmanagedType.IUnknown)] out object ppvObject);
    public static void InitDpi() {
        SetProcessDpiAwarenessContext(new IntPtr(-4));
    }
    public static void Wake(IntPtr hwnd) {
        Guid iid = new Guid("{618736e0-3c3d-11cf-810c-00aa00389b71}");
        object obj = null;
        AccessibleObjectFromWindow(hwnd, 0xFFFFFFFCu, ref iid, out obj);
    }
}
"@
[RafiqAccWake]::InitDpi()

$cond = New-Object System.Windows.Automation.OrCondition(
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::MenuItem)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Hyperlink)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::ComboBox)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::CheckBox)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::ListItem))
)

while (($line = [Console]::In.ReadLine()) -ne $null) {
    $line = $line.Trim()
    if (-not $line) { continue }
    if ($line -eq "QUIT") { break }
    try {
        $req = $line | ConvertFrom-Json
        $hwnd = [IntPtr]([int64]$req.hwnd)
        $maxN = [int]$req.max
        [RafiqAccWake]::Wake($hwnd)
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
        if ($null -eq $root) {
            [Console]::Out.WriteLine("[]")
            [Console]::Out.Flush()
            continue
        }
        $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
        $items = New-Object System.Collections.ArrayList
        for ($i = 0; $i -lt $all.Count -and $items.Count -lt $maxN; $i++) {
            $c = $all[$i].Current
            if ($c.IsOffscreen) { continue }
            $r = $c.BoundingRectangle
            if ([double]::IsInfinity($r.Left) -or $r.Width -lt 6 -or $r.Height -lt 6) { continue }
            $role = $c.ControlType.ProgrammaticName -replace '^ControlType\.', ''
            $name = ($c.Name -as [string])
            if (-not $name) { $name = ($c.AutomationId -as [string]) }
            if (-not $name -and $role -ne 'Edit') { continue }
            if (-not $name) { $name = 'Text Input' }
            [void]$items.Add(@{
                role = $role
                name = $name.Trim()
                l = [int]$r.Left
                t = [int]$r.Top
                r = [int]($r.Left + $r.Width)
                b = [int]($r.Top + $r.Height)
            })
        }
        $json = ConvertTo-Json -InputObject @($items) -Compress
        if (-not $json) { $json = "[]" }
        [Console]::Out.WriteLine($json)
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine("[]")
        [Console]::Out.Flush()
    }
}
"""


def get_dwm_window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Returns visible (left, top, right, bottom) frame bounds via DWM (no invisible shadow)."""
    if sys.platform != "win32" or not hwnd:
        return None
    rect = wintypes.RECT()
    try:
        DWMWA_EXTENDED_FRAME_BOUNDS = 9
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        pass
    try:
        if ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            if rect.right > rect.left and rect.bottom > rect.top:
                return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        pass
    return None


def synthesize_titlebar_controls(
    win_rect: Tuple[int, int, int, int],
) -> List[Dict[str, object]]:
    """Synthesizes exact Windows 11 titlebar Close/Maximize/Minimize button rects."""
    l, t, r, b = win_rect
    if (r - l) < 180 or (b - t) < 80:
        return []
    btn_w = 46
    btn_h = 32
    return [
        {
            "role": "Button",
            "name": "Close Window (X)",
            "l": r - btn_w,
            "t": t,
            "r": r,
            "b": t + btn_h,
        },
        {
            "role": "Button",
            "name": "Maximize / Restore Window",
            "l": r - btn_w * 2,
            "t": t,
            "r": r - btn_w,
            "b": t + btn_h,
        },
        {
            "role": "Button",
            "name": "Minimize Window",
            "l": r - btn_w * 3,
            "t": t,
            "r": r - btn_w * 2,
            "b": t + btn_h,
        },
    ]


class UIABridge:
    """Thread-safe warm Windows UIAutomation client."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None

    def _ensure_proc(self) -> Optional[subprocess.Popen]:
        if sys.platform != "win32":
            return None
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        try:
            self._proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    _UIA_WORKER_PS1,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return self._proc
        except Exception:
            self._proc = None
            return None

    def query_controls(self, hwnd: int, max_elements: int = 30, timeout: float = 1.2) -> List[Dict[str, object]]:
        """Queries interactive UIAutomation descendants of hwnd."""
        if sys.platform != "win32" or not hwnd:
            return []
        result_box: List[List[Dict[str, object]]] = []

        def _io():
            with self._lock:
                proc = self._ensure_proc()
                if proc is None or proc.stdin is None or proc.stdout is None:
                    return
                try:
                    proc.stdin.write(json.dumps({"hwnd": int(hwnd), "max": int(max_elements)}) + "\n")
                    proc.stdin.flush()
                    raw = proc.stdout.readline()
                    if not raw:
                        return
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        parsed = [parsed]
                    if isinstance(parsed, list):
                        result_box.append(parsed)
                except Exception:
                    self._kill_locked()

        th = threading.Thread(target=_io, daemon=True)
        th.start()
        th.join(timeout=timeout)
        if th.is_alive():
            # Timed out on a hung window; reset worker
            try:
                if self._proc is not None:
                    self._proc.kill()
            except Exception:
                pass
            return []
        return result_box[0] if result_box else []

    def _kill_locked(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass
            self._proc = None


_GLOBAL_BRIDGE: Optional[UIABridge] = None


def get_uia_bridge() -> UIABridge:
    global _GLOBAL_BRIDGE
    if _GLOBAL_BRIDGE is None:
        _GLOBAL_BRIDGE = UIABridge()
    return _GLOBAL_BRIDGE
