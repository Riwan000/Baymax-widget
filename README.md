# AI Sessions Widget & Companion

A lightweight, always-on-top desktop widget and roaming taskbar companion (**Baymax**) for Windows that tracks your **Claude Code** and **Google Antigravity** sessions in real time.

![AI Sessions Widget in Emerald theme showing active Claude Code and Google Antigravity sessions, token and context pills, 1-click Permission Popup, and Baymax companion in waddling, recharge station, and superhero mech armor modes](docs/screenshot.png)

> **Note:** Windows only. Built for Claude Code and Google Antigravity. Unofficial community tool, not affiliated with Anthropic or Google.

---

## Features

- **Live Multi-Tool Tracking**: Monitor active sessions across **Claude Code** and **Google Antigravity** side-by-side with official source logos, elapsed turn time, and real-time status (*running*, *thinking*, *editing*, *idle*, *done*, or *waiting for permission*).
- **Tool Personality Tags**: Dynamic verbs and icons reflect what each session is actively doing (`✏️ Editing`, `⚡ Running`, `📖 Reading`, `🔍 Searching`, `🧠 Thinking`, `💤 Idle`, `✅ Done`).
- **Baymax Desktop Companion**: An animated companion roaming your taskbar with signature Big Hero 6 mechanics:
  - **Normal / Waddling Mode**: Classic marshmallow-white inflatable body with subtle arm sways, bouncy waddle, and iconic `( •—• )` face.
  - **Working Mode**: Sweeping vertical emerald and white code scan beam while AI tools are running.
  - **Alert Mode**: Suits up in Malachite & Spruce superhero mech armor with jet thrusters, wing flames, and glowing white HUD visor eyes `( •—• )` when permission is needed.
  - **Recharge Station**: Returns to his charging bay box and deflates to sleep with animated power level bars and floating `z`s when all sessions are idle. Inflates out upon new prompts.
  - **Clean Matte Speech Bubble**: Deep spruce `#061a14` card with malachite border and downward pointer, showing active task icons and rotating multi-task preview.
- **1-Click Permission Popup**: When any session needs approval (e.g. `git push`, bash commands, gated tools), click Baymax to open an interactive floating card directly on your desktop:
  - View full word-wrapped permission prompts.
  - Click **Allow**, **Deny**, **Always**, **Skip**, etc., without having to find or switch to your terminal!
  - **Claude Code**: Automatically focuses the terminal and types the response via Win32 process tree resolution (`send_permission.ps1`).
  - **Google Antigravity**: Communicates decision directly via atomic response files read by the PreToolUse lifecycle hook.
  - Cards auto-dismiss as sessions resolve.
- **Click to Focus**: Click any session row in the widget to instantly bring its terminal or IDE window to the foreground.
- **Token & Model Badges**: Clear badges display the active AI model (e.g. `Sonnet 3.7`, `Gemini 2.5 Pro`, `Opus 3.5`), turn token usage, and cumulative context size with multi-tier color alerts (`>100k`, `>150k`, `>200k`).
- **OpenRouter Balance Tracker**: Real-time cloud credit and money telemetry displaying remaining OpenRouter balance (e.g. `🪙 $1.02`), usage totals, and low-balance alerts across the mini sessions header, game companion HUD, live missions overview, and system tray.
- **Sound & System Tray Alerts**: Chimes on completed long tasks (>5s) or permission requests. The system tray icon glows green normally and turns red when permission is needed.
- **Task History**: Automatically appends completed sessions, duration, model, and token telemetry to `history.csv`.
- **Emerald Theme**: Modern dark-green glassmorphism interface styled in deep spruce (`#061a14`) with malachite accents (`#00a86b`).

---

## Quick Start

### 1. Install

Open PowerShell in the `widget` folder:

```powershell
# Create and activate virtual environment
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# Wire hooks for both Claude Code and Google Antigravity:
python install.py --all
```

*(You can also use `python install.py --claude` or `python install.py --antigravity` to set up hooks individually).*

`requirements.txt` covers both the core UI (PySide6) and the companion features (dashboard, Telegram bridge, Baymax brain). The widget keeps running if a companion feature fails to start, so a missing package shows up only in the log: check `companion/outputs/baymax.log` (rotating, 1 MB x 3) if the dashboard or Telegram bridge doesn't come up.

### 2. Run

```powershell
# Run with console
.venv\Scripts\python.exe app.py

# Or run silently in the background (no console window)
.venv\Scripts\pythonw.exe app.py
```

> **Auto-start with sessions**: Once hooks are installed, the widget automatically launches when you start a session in Claude Code or Antigravity, and closes when all sessions end.

---

## Usage & Controls

- **Click Baymax**: 
  - When sessions need approval, opens the **1-Click Permission Popup** directly above him.
  - Otherwise, toggles the **AI Sessions** window anchored smoothly above his head.
- **Drag Baymax**: Move him anywhere along your taskbar across multiple monitors with automatic taskbar edge snapping.
- **Click a Session**: Brings that session's terminal or IDE window straight to the foreground.
- **Header Controls**:
  - `▾` / `▸`: Collapse the window to just the title bar, or expand it back.
  - `—`: Hide the window to the system tray.
- **System Tray Icon**:
  - Left-click tray icon to show or hide the widget.
  - Right-click tray icon to toggle **Avatar Mode** on/off, **Clear finished** sessions, or **Quit**.
  - The tray icon mirrors permission status (green = healthy, red = permission needed).
- **Start on Windows Login (Optional)**: Run `python install.py --autostart` to start the widget on Windows boot (remove anytime with `--remove-autostart`).

---

## Running Tests

```powershell
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\pytest tests/
```

---

## Project Structure

```
widget/
  app.py                  # Main entry point, system tray icon, and polling loop
  status_store.py         # Reads and manages session data from disk
  focus_session.ps1       # Win32 script to focus terminal/IDE window on row click
  send_permission.ps1     # Win32 script to forward permission keystrokes to terminal
  install.py              # Installs hooks into Claude Code and Antigravity
  history.csv             # Completed tasks log (model, duration, tokens)
  generate_screenshot.py  # Headless generator for documentation screenshots
  ui/
    avatar_window.py      # Baymax desktop companion roaming the taskbar
    permission_popup.py   # 1-Click floating permission approval dialog
    main_window.py        # Frameless sessions list window
    session_row.py        # Individual session row and badge rendering
    style.qss             # Emerald glassmorphic stylesheet
    assets/               # Official tool logos (Claude, Antigravity, Cursor)
  hooks/
    antigravity_status.py # Google Antigravity lifecycle hook
    widget_status.py      # Claude Code lifecycle hook
  tests/                  # Full pytest test suite (226 unit tests)
  docs/
    screenshot.png        # UI and companion mascot screenshot
```
