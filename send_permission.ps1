<#
.SYNOPSIS
  Types a permission answer + Enter into the terminal window hosting a
  specific Claude Code session, identified by its claude.exe PID.

  Called only through permission_delivery.py (popup, game window, Mission
  Control, Telegram). Keystrokes go to whatever window is foreground, so this
  script refuses to type unless it is certain that window is the session's
  terminal - a wrong-window "y{ENTER}" can confirm a dialog or open a file.

  Strategy (mirrors focus_session.ps1):
    - Refuse unless ShellPid is still claude.exe (pids are recycled).
    - Walk up the process tree to the first ancestor owning a visible window,
      never stopping on shell/system processes such as explorer.exe.
    - Borrow foreground permission via AttachThreadInput, SetForegroundWindow.
    - Re-check the foreground window's process IMMEDIATELY before SendKeys;
      SetForegroundWindow's return value alone is not proof of focus.
    - Refuse to type when the window hosts more than one claude.exe. Under
      Windows Terminal (and any ConPTY host) the first "visible" window up the
      tree is the shell's 0x0 PseudoConsoleWindow, whose OWNER is the real
      terminal window shared by every tab. Keystrokes go to whichever tab is
      active and no API exposes which one that is, so the foreground check
      alone passes for ANY tab. So: resolve each session to its real top-level
      host window, and if several claude.exe share it, only focus it and
      return AMBIGUOUS_WINDOW so the caller says "answer in the terminal".

  Prints exactly one of: SENT:<answer> / AMBIGUOUS_WINDOW:<sessions> /
  FOCUS_DENIED / NOT_FOUND / ERROR:<msg>, and always exits 0 - the caller
  parses the line. -CheckOnly does the window lookup and ambiguity check but
  never focuses or types; it prints WOULD_SEND:<ownerPid>:<ownerName> instead
  of focusing (diagnostics and verification only).
#>
param(
    [Parameter(Mandatory = $true)]
    [int]$ShellPid,

    [Parameter(Mandatory = $true)]
    [string]$Answer,

    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'

$MaxAncestorDepth = 16
$FocusSettleMs = 120
# Windows that can appear in a claude.exe ancestor chain but never host its
# prompt. Typing Enter into Explorer opens whatever is selected.
$NeverTypeInto = @('explorer.exe', 'sihost.exe', 'svchost.exe', 'dwm.exe',
                   'winlogon.exe', 'csrss.exe', 'services.exe', 'wininit.exe',
                   'userinit.exe', 'runtimebroker.exe')

$LogPath = Join-Path $env:USERPROFILE ".claude\widget-status\_perm_send.log"

function Write-Log([string]$line) {
    try {
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $LogPath -Value "$ts  $line" -ErrorAction SilentlyContinue
    } catch {}
}

# Only plain alphanumeric tokens are ever legitimate (y, n, always, 1, 2...).
# Rejecting everything else also removes any need to escape SendKeys syntax.
if ($Answer -notmatch '^[A-Za-z0-9]{1,16}$') {
    Write-Log "ERROR pid=$ShellPid invalid answer rejected"
    Write-Output "ERROR:invalid answer"
    exit 0
}

try {
    Add-Type -AssemblyName System.Windows.Forms

    Add-Type @"
using System;
using System.Runtime.InteropServices;
public class PermWin32 {
    public delegate bool EnumWindowsProc(IntPtr hwnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lp);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, System.Text.StringBuilder name, int max);
}
"@

    function Get-WindowProcessId([IntPtr]$hwnd) {
        [uint32]$windowPid = 0
        [PermWin32]::GetWindowThreadProcessId($hwnd, [ref]$windowPid) | Out-Null
        return [int]$windowPid
    }

    function Get-WindowThreadId([IntPtr]$hwnd) {
        # The return value is the thread id (what AttachThreadInput needs);
        # the out-parameter is the process id.
        [uint32]$unusedPid = 0
        return [PermWin32]::GetWindowThreadProcessId($hwnd, [ref]$unusedPid)
    }

    function Focus-Hwnd([IntPtr]$hwnd) {
        if ([PermWin32]::IsIconic($hwnd)) {
            [PermWin32]::ShowWindow($hwnd, 9) | Out-Null   # SW_RESTORE
        }
        $fgTid = Get-WindowThreadId ([PermWin32]::GetForegroundWindow())
        $myTid = [PermWin32]::GetCurrentThreadId()
        $attached = $false
        if ($fgTid -ne 0 -and $fgTid -ne $myTid) {
            $attached = [PermWin32]::AttachThreadInput($myTid, $fgTid, $true)
        }
        [PermWin32]::SetForegroundWindow($hwnd) | Out-Null
        [PermWin32]::BringWindowToTop($hwnd) | Out-Null
        if ($attached) {
            [PermWin32]::AttachThreadInput($myTid, $fgTid, $false) | Out-Null
        }
    }

    # pid -> first visible top-level window. Note: $pid is a read-only
    # automatic variable in PowerShell, so it must not be used as a name here.
    $windowsByPid = @{}
    $callback = [PermWin32+EnumWindowsProc] {
        param([IntPtr]$hwnd, [IntPtr]$lp)
        if ([PermWin32]::IsWindowVisible($hwnd)) {
            $ownerPid = Get-WindowProcessId $hwnd
            if (-not $windowsByPid.ContainsKey($ownerPid)) { $windowsByPid[$ownerPid] = $hwnd }
        }
        return $true
    }
    [PermWin32]::EnumWindows($callback, [IntPtr]::Zero) | Out-Null

    # Keys cast to [int]: CIM returns UInt32 ids, and a hashtable keyed by
    # UInt32 never matches an Int32 lookup.
    $parentOf = @{}
    $nameOf = @{}
    Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name | ForEach-Object {
        $parentOf[[int]$_.ProcessId] = [int]$_.ParentProcessId
        $nameOf[[int]$_.ProcessId] = ([string]$_.Name).ToLowerInvariant()
    }

    if ($nameOf[$ShellPid] -ne 'claude.exe') {
        Write-Log "NOT_FOUND pid=$ShellPid (not claude.exe - stale record?)"
        Write-Output "NOT_FOUND"
        exit 0
    }

    $GW_OWNER = 4

    # The top-level window that actually receives keystrokes for this pid's
    # session: first visible window up the ancestor chain, with a ConPTY
    # PseudoConsoleWindow replaced by its owner (the terminal's real window).
    function Get-HostWindow([int]$startPid) {
        $visited = New-Object 'System.Collections.Generic.HashSet[int]'
        $current = $startPid
        for ($i = 0; $i -lt $MaxAncestorDepth; $i++) {
            if (-not $current -or -not $visited.Add($current)) { break }
            if ($NeverTypeInto -contains $nameOf[$current]) { break }
            if ($windowsByPid.ContainsKey($current)) {
                $found = $windowsByPid[$current]
                $className = New-Object System.Text.StringBuilder 256
                [PermWin32]::GetClassName($found, $className, 256) | Out-Null
                if ($className.ToString() -eq 'PseudoConsoleWindow') {
                    $found = [PermWin32]::GetWindow($found, $GW_OWNER)
                }
                return $found
            }
            if (-not $parentOf.ContainsKey($current)) { break }
            $current = $parentOf[$current]
        }
        return [IntPtr]::Zero
    }

    $hwnd = Get-HostWindow $ShellPid
    if ($hwnd -eq [IntPtr]::Zero) {
        Write-Log "NOT_FOUND pid=$ShellPid answer=$Answer"
        Write-Output "NOT_FOUND"
        exit 0
    }
    $targetPid = Get-WindowProcessId $hwnd
    if ($NeverTypeInto -contains $nameOf[$targetPid]) {
        Write-Log "NOT_FOUND pid=$ShellPid host window belongs to $($nameOf[$targetPid])"
        Write-Output "NOT_FOUND"
        exit 0
    }

    # How many Claude Code sessions share this exact top-level window?
    $hostedSessions = 0
    foreach ($candidate in @($nameOf.Keys | Where-Object { $nameOf[$_] -eq 'claude.exe' })) {
        if ((Get-HostWindow ([int]$candidate)) -eq $hwnd) { $hostedSessions++ }
    }

    if ($hostedSessions -gt 1) {
        if (-not $CheckOnly) { Focus-Hwnd $hwnd }
        Write-Log "AMBIGUOUS_WINDOW pid=$ShellPid hwnd=$hwnd sessions=$hostedSessions answer=$Answer (focused only, nothing typed)"
        Write-Output "AMBIGUOUS_WINDOW:$hostedSessions"
        exit 0
    }

    if ($CheckOnly) {
        Write-Output "WOULD_SEND:${targetPid}:$($nameOf[$targetPid]):$hwnd"
        exit 0
    }

    Focus-Hwnd $hwnd
    # Let the window process the activation before keystrokes arrive.
    Start-Sleep -Milliseconds $FocusSettleMs

    # Last check, immediately before typing: the foreground window must be
    # exactly the host window. If focus was refused or stolen, type nothing.
    $foreground = [PermWin32]::GetForegroundWindow()
    if ($foreground -ne $hwnd) {
        $foregroundPid = Get-WindowProcessId $foreground
        Write-Log "FOCUS_DENIED pid=$ShellPid hwnd=$hwnd fg=$foreground fgPid=$foregroundPid answer=$Answer"
        Write-Output "FOCUS_DENIED"
        exit 0
    }

    [System.Windows.Forms.SendKeys]::SendWait("$Answer{ENTER}")

    Write-Log "SENT pid=$ShellPid hwnd=$hwnd answer=$Answer"
    Write-Output "SENT:$Answer"

} catch {
    Write-Log "ERROR pid=$ShellPid answer=$Answer err=$($_.Exception.Message)"
    Write-Output "ERROR:$($_.Exception.Message)"
    exit 0
}
