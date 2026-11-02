# AI Sessions Widget & Companion

A lightweight, always-on-top desktop widget and roaming taskbar companion (**Baymax**) for Windows that tracks your **Claude Code** and **Google Antigravity** sessions in real time.

![AI Sessions Widget in Emerald theme showing active Claude Code and Google Antigravity sessions, token and context pills, 1-click Permission Popup, and Baymax companion in waddling, recharge station, and superhero mech armor modes](docs/screenshot.png)

> **Note:** Windows only. Built for Claude Code and Google Antigravity. Unofficial community tool, not affiliated with Anthropic or Google.

---

## Features

- **Live Multi-Tool Tracking**: Monitor active sessions across **Claude Code** and **Google Antigravity** side-by-side with official source logos, elapsed turn time, and real-time status (*running*, *thinking*, *editing*, *idle*, *done*, or *waiting for permission*).
- **Tool Personality Tags**: Dynamic verbs and icons reflect what each session is actively doing (`âœï¸ Editing`, `âš¡ Running`, `ðŸ“– Reading`, `ðŸ” Searching`, `ðŸ§  Thinking`, `ðŸ’¤ Idle`, `âœ… Done`).
- **Baymax Desktop Companion**: An animated companion roaming your taskbar with signature Big Hero 6 mechanics:
  - **Normal / Waddling Mode**: Classic marshmallow-white inflatable body with subtle arm sways, bouncy waddle, and iconic `( â€¢â€”â€¢ )` face.
  - **Working Mode**: Sweeping vertical emerald and white code scan beam while AI tools are running.
  - **Alert Mode**: Suits up in Malachite & Spruce superhero mech armor with jet thrusters, wing flames, and glowing white HUD visor eyes `( â€¢â€”â€¢ )` when permission is needed.
  - **Recharge Station**: Returns to his charging bay box and deflates to sleep with animated power level bars and floating `z`s when all sessions are idle. Inflates out upon new prompts.
  - **Clean Matte Speech Bubble**: Deep spruce `#061a14` card with malachite border and downward pointer, showing active task icons and rotating multi-task preview.
- **1-Click Permission Popup**: When any session needs approval (e.g. `git push`, bash commands, gated tools), click Baymax to open an interactive floating card directly on your desktop:
  - View full word-wrapped permission prompts.
  - Click **Allow**, **Deny** or **Always** without having to find or switch to your terminal!
  - **Claude Code**: Answered through Claude Code's own `PermissionRequest` hook - never by typing into a window. See [How remote approvals work](#how-remote-approvals-work).
  - **Google Antigravity**: Communicates decision directly via atomic response files read by the PreToolUse lifecycle hook.
  - Cards auto-dismiss as sessions resolve.
- **Mission Control & Telegram**: The same approvals are available from the local Mission Control dashboard and, once paired, from Telegram buttons on your phone.
- **Click to Focus**: Click any session row in the widget to instantly bring its terminal or IDE window to the foreground.
- **Token & Model Badges**: Clear badges display the active AI model (e.g. `Sonnet 3.7`, `Gemini 2.5 Pro`, `Opus 3.5`), turn token usage, and cumulative context size with multi-tier color alerts (`>100k`, `>150k`, `>200k`).
- **OpenRouter Balance Tracker**: Real-time cloud credit and money telemetry displaying remaining OpenRouter balance (e.g. `ðŸª™ $1.02`), usage totals, and low-balance alerts across the mini sessions header, game companion HUD, live missions overview, and system tray.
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

`install.py` bakes the Python you run it with into every hook command, so run it with the interpreter you want the hooks to use (a plain system Python is fine - the hooks are stdlib-only). **Re-run it after updating the widget**, after moving the folder, or after switching Python installs. It is idempotent and backs up `settings.json` first. Updating from a version that typed approvals into the terminal in particular needs a re-run: that is what registers the new `PermissionRequest` hook, and until then Claude Code prompts can only be answered in the terminal.

The requirements come in two groups:

- `requirements.txt` - the widget itself (PySide6) **plus** the companion features: Mission Control (FastAPI, Uvicorn, Pydantic), the Telegram bridge (python-telegram-bot) and the Baymax brain (LangGraph). The companion packages are optional in practice: `app.py` treats each feature as best-effort, so a missing package disables that feature instead of crashing the widget.
- `requirements-dev.txt` - everything above plus pytest, for running the test suite.

Because a failed companion feature doesn't stop the widget, its only trace is the log: **`companion/outputs/baymax.log`** (rotating, 1 MB x 3 files) collects everything the widget process and its companion threads report. Look there first if the dashboard or the Telegram bridge doesn't come up. Telegram pairing codes are deliberately never written to it, since logs get pasted into bug reports.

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
  - `â–¾` / `â–¸`: Collapse the window to just the title bar, or expand it back.
  - `â€”`: Hide the window to the system tray.
- **System Tray Icon**:
  - Left-click tray icon to show or hide the widget.
  - Right-click tray icon to toggle **Avatar Mode** on/off, **Clear finished** sessions, or **Quit**.
  - The tray icon mirrors permission status (green = healthy, red = permission needed).
- **Start on Windows Login (Optional)**: Run `python install.py --autostart` to start the widget on Windows boot (remove anytime with `--remove-autostart`).

---

## How remote approvals work

Approving a Claude Code prompt from the popup, the dashboard or Telegram used to work by bringing the terminal to the front and *typing* the answer into it. That turned out to be unfixable: keystrokes go to whatever has keyboard focus, and on Windows the widget can't tell which window or tab that really is. With several Claude tabs in one Windows Terminal window, or several VS Code windows, the answer could land in a different session - or in an editor. So typing was removed entirely.

Claude Code now gets its answer the same way Antigravity always has - through a file the hook waits for:

1. When Claude Code is about to ask for permission, it runs the widget's **`PermissionRequest`** hook. The hook marks the session as *waiting for permission*, with the full command or file path, and a random per-request id.
2. The popup, game window, dashboard and Telegram show the prompt. Your click writes `_perm_response_<session>_<id>.json` into `~/.claude/widget-status/`.
3. The hook picks the file up (it checks every 100 ms) and hands Claude Code the decision: **Allow**, **Deny** (Claude is told it was denied from the widget), or **Always** - allow, plus the "don't ask again" rule Claude Code itself suggested for this prompt. Only allow rules, extra working directories and accept-edits mode are ever echoed back; a mode switch to bypass-permissions never is. **Always** is only on the popup: a one-tap approve from your phone or the dashboard is always a plain allow.

**It falls back to the terminal, never to "allow".** The hook only waits while the widget is actually running (it checks that the process holding `_widget.lock` is alive), and only for a short while. On a timeout, an unreadable or mismatched answer, the widget exiting, or any error at all, the hook says nothing - and Claude Code shows its normal terminal prompt, exactly as if the widget weren't installed. An answer file for an older request, or one that isn't an exact `allow`/`deny`, is ignored.

The wait is **20 seconds** by default; set `WIDGET_PERMISSION_WAIT_SECONDS` (in the environment Claude Code runs in) to change it - `0` turns remote answers off, and values are capped at 110 s because `install.py` gives the hook a 120 s timeout. Short is deliberate: Claude Code's documentation doesn't say whether its terminal dialog is drawn while the hook is still running, so the widget assumes it isn't - if you're sitting at the terminal, a long wait would mean staring at a prompt you can't answer yet.

When a prompt *can't* be answered remotely - the hook timed out, the widget wasn't running when it fired, or the hooks were installed by an older `install.py` - every surface says **"answer in the terminal"** and offers a **Focus terminal** button instead (the same window-focusing as clicking a session row; it never types). If you click Approve just as the hook gives up, you're told it didn't arrive rather than shown a false "Approved".

A running Mission Control window or Telegram bot on its own isn't enough for remote answers: the hook waits only while the widget (`app.py`) is running, since that's what hosts them normally.

### Telegram

The bot token comes from `TELEGRAM_BOT_TOKEN` or `companion/data/config.json`. A new bot is **unpaired** and answers nobody - it never binds to whoever messages it first. To pair your account:

1. Start the widget. It creates a one-time pairing code and writes it to **`companion/data/telegram_pairing_code.txt`** (the log only says where to look, never the code itself).
2. Send the bot `/start <code>` from your own Telegram account, in a private chat.

The code is **single use** (the file is deleted once it's redeemed) and **expires after 10 minutes**. After that, any `/start` the bot receives while still unpaired - or a widget restart - writes a fresh one; a code that is still valid is never rotated, so strangers spamming the bot can't push yours out. Five wrong guesses lock that Telegram account out of pairing until the widget restarts, without affecting yours. The pairing itself is saved in `companion/data/config.json`; from then on only that account's taps are honored, and only in a private chat. Approval buttons name the specific pending prompt, so a button tapped late can't answer a newer one.

### Mission Control dashboard

Mission Control is served by the widget at `http://127.0.0.1:8642` (`BAYMAX_DASHBOARD_PORT` to change it), on loopback only. Since it can approve tool calls, being on localhost isn't treated as enough - any web page you visit could otherwise send requests to it. Every request must carry the `127.0.0.1`/`localhost` Host header (which defeats DNS rebinding), every API call needs a random token generated fresh on each launch and handed only to the dashboard page itself, and a state-changing request from any other Origin is refused. The page can't be framed, and an Approve click is bound to the exact prompt the page showed.

---

## Running Tests

```powershell
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\pytest tests/
```

No window appears and no real permission prompt is triggered: the hook tests drive `hooks/widget_status.py` in-process against a temporary status directory.

---

## Project Structure

```
widget/
  app.py                  # Main entry point, system tray icon, and polling loop
  status_store.py         # Reads and manages session data from disk
  permission_delivery.py  # The one approval path: writes per-request response files
  logging_setup.py        # Rotating log at companion/outputs/baymax.log
  focus_session.ps1       # Win32 script to focus terminal/IDE window (never types)
  install.py              # Installs hooks into Claude Code and Antigravity
  openrouter_credits.py   # OpenRouter balance lookup
  history.csv             # Completed tasks log (model, duration, tokens)
  generate_screenshot.py  # Headless generator for documentation screenshots
  requirements.txt        # Widget + companion features
  requirements-dev.txt    # ...plus pytest
  ui/
    avatar_window.py      # Baymax desktop companion roaming the taskbar
    permission_popup.py   # 1-Click floating permission approval dialog
    permission_relay.py   # Runs approvals off the GUI thread
    game_window.py        # Companion game / missions window
    main_window.py        # Frameless sessions list window
    session_row.py        # Individual session row and badge rendering
    style.qss             # Emerald glassmorphic stylesheet
    assets/               # Official tool logos (Claude, Antigravity, Cursor)
  hooks/
    antigravity_status.py # Google Antigravity lifecycle hook
    widget_status.py      # Claude Code lifecycle + PermissionRequest hook
  companion/
    dashboard/            # Mission Control (FastAPI server, app window, static UI)
    telegram_bridge/      # Telegram bot, pairing, session watcher
    brain/                # Baymax brain (LangGraph) and SQLite memory
    game/                 # RPG leveling, quests, achievements
    health/               # Developer health sensors
    scanner/              # Project / developer-DNA scanners
    data/                 # config.json, Telegram pairing code (local only)
    outputs/              # baymax.log
  tests/                  # Full pytest test suite (447 tests)
  docs/
    screenshot.png        # UI and companion mascot screenshot
```
