<#
.SYNOPSIS
  Sends a permission response keypress to the terminal window hosting a
  specific Claude Code session, identified by its shell PID.

  This is called by the Baymax permission popup widget when the user clicks
  Allow / Deny / Always / etc., so they can respond to Claude Code permission
  prompts without switching to the terminal manually.

  Uses the same window-finding strategy as focus_session.ps1:
    - Walk the process tree from ShellPid to find the terminal window.
    - Borrow foreground permission via AttachThreadInput.
    - Focus the window with SetForegroundWindow.
    - Type the answer + Enter via SendKeys.

  Prints one of: SENT:<answer> / FOCUS_DENIED / NOT_FOUND / ERROR:<msg>
#>
param(
    [Parameter(Mandatory = $true)]
    [int]$ShellPid,

    [Parameter(Mandatory = $true)]
    [string]$Answer
)

$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Windows.Forms

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class PermWin32 {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
}
"@

$LogPath = Join-Path $env:USERPROFILE ".claude\widget-status\_perm_send.log"

function Write-Log([string]$line) {
    try {
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $LogPath -Value "$ts  $line" -ErrorAction SilentlyContinue
    } catch {}
}

function Get-WindowThreadId([IntPtr]$hwnd) {
    [uint32]$unused = 0
    return [PermWin32]::GetWindowThreadProcessId($hwnd, [ref]$unused)
}

function Focus-Hwnd([IntPtr]$hwnd) {
    if ($hwnd -eq [IntPtr]::Zero) { return $false }
    if ([PermWin32]::IsIconic($hwnd)) {
        [PermWin32]::ShowWindow($hwnd, 9) | Out-Null   # SW_RESTORE
    }
    $fg      = [PermWin32]::GetForegroundWindow()
    $fgTid   = Get-WindowThreadId $fg
    $myTid   = [PermWin32]::GetCurrentThreadId()
    $tgtTid  = Get-WindowThreadId $hwnd
    [PermWin32]::AttachThreadInput($myTid, $fgTid, $true)  | Out-Null
    [PermWin32]::AttachThreadInput($myTid, $tgtTid, $true) | Out-Null
    $ok = [PermWin32]::SetForegroundWindow($hwnd)
    [PermWin32]::AttachThreadInput($myTid, $tgtTid, $false) | Out-Null
    [PermWin32]::AttachThreadInput($myTid, $fgTid, $false)  | Out-Null
    return $ok
}

# --- Walk process tree to enumerate windows owned by ancestors of ShellPid ---

Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class PermEnum {
    public delegate bool EnumWindowsProc(IntPtr hwnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lp);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
}
"@

function Get-AllWindowsByPid {
    $map = @{}
    $cb = [PermEnum+EnumWindowsProc] {
        param([IntPtr]$hwnd, [IntPtr]$lp)
        if ([PermEnum]::IsWindowVisible($hwnd)) {
            [uint32]$pid = 0
            [PermEnum]::GetWindowThreadProcessId($hwnd, [ref]$pid) | Out-Null
            if (-not $map.ContainsKey([int]$pid)) { $map[[int]$pid] = [System.Collections.Generic.List[IntPtr]]::new() }
            $map[[int]$pid].Add($hwnd)
        }
        return $true
    }
    [PermEnum]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $map
}

function Get-ProcessMap {
    $snap = [System.Diagnostics.Process]::GetProcesses()
    $map  = @{}
    foreach ($p in $snap) {
        try { $map[$p.Id] = $p.Id  # just record existence
        } catch {}
    }
    # Use WMI for parent relationships
    $wmi = Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,Name
    $parents = @{}
    foreach ($w in $wmi) { $parents[$w.ProcessId] = $w.ParentProcessId }
    return $parents
}

try {
    $parents   = Get-ProcessMap
    $windowMap = Get-AllWindowsByPid

    # Walk up from ShellPid looking for a process that owns a visible window
    $current = $ShellPid
    $hwnd    = [IntPtr]::Zero
    for ($i = 0; $i -lt 16; $i++) {
        if ($windowMap.ContainsKey($current)) {
            $hwnd = $windowMap[$current][0]
            break
        }
        $parent = $parents[$current]
        if (-not $parent -or $parent -eq $current -or $parent -eq 0) { break }
        $current = $parent
    }

    if ($hwnd -eq [IntPtr]::Zero) {
        Write-Log "NOT_FOUND pid=$ShellPid answer=$Answer"
        Write-Output "NOT_FOUND"
        exit 0
    }

    $focused = Focus-Hwnd $hwnd
    if (-not $focused) {
        Write-Log "FOCUS_DENIED pid=$ShellPid hwnd=$hwnd answer=$Answer"
        Write-Output "FOCUS_DENIED"
        exit 0
    }

    # Small delay so the window can process the focus event before keystrokes
    Start-Sleep -Milliseconds 120

    # Escape special SendKeys characters in the answer: +^%~(){}[]
    $escaped = $Answer -replace '([+^%~(){}[\]])', '{$1}'
    [System.Windows.Forms.SendKeys]::SendWait("$escaped{ENTER}")

    Write-Log "SENT pid=$ShellPid hwnd=$hwnd answer=$Answer"
    Write-Output "SENT:$Answer"

} catch {
    Write-Log "ERROR pid=$ShellPid answer=$Answer err=$($_.Exception.Message)"
    Write-Output "ERROR:$($_.Exception.Message)"
    exit 0
}
