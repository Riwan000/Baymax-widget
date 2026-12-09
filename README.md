# AI Sessions Widget & Baymax Companion

A lightweight, always-on-top desktop widget and roaming taskbar companion (**Baymax**) for Windows that tracks your **Claude Code** and **Google Antigravity** sessions in real time, with 1-click permission approvals, developer health sensors, RPG progression, a local Mission Control dashboard, and an optional Telegram bridge.

![AI Sessions Widget in Emerald theme showing active Claude Code and Google Antigravity sessions, token and context pills, 1-click Permission Popup, and Baymax companion in waddling, recharge station, and superhero mech armor modes](docs/screenshot.png)

> **Note:** Windows only (Windows 10/11). Built for Claude Code and Google Antigravity. Unofficial community open-source project under the [MIT License](LICENSE), not affiliated with Anthropic or Google.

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
  - Click **Allow**, **Deny**, or **Always** without having to find or switch to your terminal.
  - **Claude Code**: Answered through Claude Code's own `PermissionRequest` hook — never by typing into a window. See [How remote approvals work](#how-remote-approvals-work).
  - **Google Antigravity**: Communicates decisions directly via atomic response files read by the `PreToolUse` lifecycle hook.
  - Cards auto-dismiss as sessions resolve.
- **Native Game Companion & RPG Progression**: Persistent XP leveling, daily quests (AI missions, focus streaks, hydration, breaks), HP/energy bars, and achievements backed by SQLite + JSON save backups (`ui/game_window.py`, `companion/game/`).
- **Developer Health & Ergonomics Sensors**: Uses Windows idle tracking (`GetLastInputInfo`) to monitor continuous screen focus, 20-20-20 eye-strain reminders, posture & hydration prompts, circadian sleep/wake rhythms, cortisol error-spike detection, and a late-night guard past 1:30 AM.
- **Mission Control Dashboard & Telegram Bridge**: The same live status, health vitals, and remote permission approvals are available from the local Mission Control web dashboard (`http://127.0.0.1:8642` or standalone desktop window) and, once paired, from Telegram buttons on your phone.
- **Local Baymax Brain (Optional Ollama)**: LangGraph-powered conversational and Code Doctor assistant with local SQLite developer memory, CLI chat (`companion/chat.py`), and Telegram chat using local Ollama models.
- **Click to Focus**: Click any session row in the widget to instantly bring its terminal or IDE window to the foreground.
- **Token & Model Badges**: Clear badges display the active AI model, turn token usage, and cumulative context size with multi-tier color alerts (`>100k`, `>150k`, `>200k`).
- **OpenRouter Balance Tracker**: Real-time cloud credit telemetry displaying remaining OpenRouter balance (e.g. `🪙 $1.02`), usage totals, and low-balance alerts across the mini sessions header, game companion HUD, Mission Control, and system tray.
- **Claude Plan-Limit Badge**: `⏱ 5h 62% · 7d 31%` in the header shows how much of your subscription's rolling 5-hour and weekly limits is used, with reset times in the tooltip. See [Claude plan-limit badge](#claude-plan-limit-badge).
- **Recent Projects**: A collapsible **Recent** list under the live rows; click a project whose session ended to reopen it with `claude --continue`. See [Recent projects](#recent-projects).
- **Sound & System Tray Alerts**: Chimes on completed long tasks (`>5s`) or permission requests. The system tray icon glows green normally and turns red when permission is needed.
- **Task History**: Automatically appends completed sessions, duration, model, and token telemetry to a local `history.csv` (gitignored).
- **Emerald Theme**: Dark-green glassmorphism interface styled in deep spruce (`#061a14`) with malachite accents (`#00a86b`).

---

## Prerequisites

- **OS:** Windows 10 or Windows 11 (uses Win32 focus APIs, `winreg`, and `GetLastInputInfo`)
- **Python:** 3.10 – 3.13
- **AI Coding Tools:** [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and/or Google Antigravity
- **Optional:**
  - [Ollama](https://ollama.com/) with a local model (default `llama3.1:8b`) if you want Baymax's conversational brain / Code Doctor
  - A Telegram bot token (from `@BotFather`) if you want mobile notifications & remote approvals
  - An OpenRouter API key (`sk-or-...`) if you want live OpenRouter balance tracking

---

## Quick Start

### 1. Clone & Install

```powershell
git clone https://github.com/Riwan000/Baymax-widget.git
cd Baymax-widget

# Create and populate the virtual environment
python -m venv .venv

# Option A - full feature set (everything the list above promises):
.venv\Scripts\pip install -r requirements.txt
# Option B - just the widget (available as extras too):
#   .venv\Scripts\pip install .
#   .venv\Scripts\pip install ".[dashboard]"   # + Mission Control
#   .venv\Scripts\pip install ".[telegram]"    # + Telegram bridge
#   .venv\Scripts\pip install ".[brain]"       # + local Baymax brain
#   .venv\Scripts\pip install ".[all]"         # everything

# Wire hooks for both Claude Code and Google Antigravity:
python install.py --all
```

*(You can also use `python install.py --claude` or `python install.py --antigravity` to set up hooks individually, or `--remove-claude` / `--remove-antigravity` to uninstall them.)*

`install.py` bakes the Python you run it with into every hook command, so run it with the interpreter you want the hooks to use (a plain system Python is fine — the hooks are stdlib-only). **Re-run it after updating the widget**, after moving the folder, or after switching Python installs. It is idempotent and backs up `settings.json` first. Updating from a version that typed approvals into the terminal in particular needs a re-run: that is what registers the `PermissionRequest` hook, and until then Claude Code prompts can only be answered in the terminal.

Dependencies are declared once in **`pyproject.toml`** as a minimal core plus optional extras, and the two requirements files just point at them:

- Core (installed by `pip install .`) — only `PySide6`, the widget itself.
- Extras — `[dashboard]` (`fastapi`, `uvicorn`, `pydantic`), `[telegram]` (`python-telegram-bot`), `[brain]` (`langgraph`), and `[all]` for the lot. The companion packages are optional in practice: `app.py` treats each feature as best-effort, so a missing package disables that feature instead of crashing the widget.
- `requirements.txt` — mirrors `.[all]`, kept for the Quick Start and CI paths.
- `requirements-dev.txt` — everything above plus `pytest`, for running the test suite.

Because a failed companion feature doesn't stop the widget, its trace is written to **`companion/outputs/baymax.log`** (rotating, 1 MB x 3 files), which collects everything the widget process and its companion threads report. Look there first if the dashboard or Telegram bridge doesn't come up. Telegram pairing codes are deliberately never written to it, since logs get pasted into bug reports.

### 2. Run

```powershell
# Run with console
.venv\Scripts\python.exe app.py

# Or run silently in the background (no console window)
.venv\Scripts\pythonw.exe app.py
```

> **Auto-start with sessions**: Once hooks are installed, the widget automatically launches when you start a session in Claude Code or Antigravity, and closes when all sessions end.

---

## Configuration & Personalization (Optional)

Everything works out of the box with zero configuration — Baymax automatically falls back to your `git config user.name` (or Windows username), your PC's hostname, and any standard project folders under your home directory (`~/Projects`, `~/Desktop/Projects`, `~/code`, `~/src`, `~/dev`).

To customize your name, workspaces, OpenRouter key, or Telegram bot, copy [`companion/data/config.example.json`](companion/data/config.example.json) to `companion/data/config.json` (gitignored):

```json
{
  "user_name": "Your Name",
  "machine_name": "My Dev PC",
  "workspaces": {
    "Projects": "~/Projects",
    "Experiments": "~/Desktop/Projects"
  },
  "openrouter_api_key": "",
  "bot_token": ""
}
```

You can also configure any option via environment variables (which take precedence over `config.json`):

| Variable | Purpose | Default |
|---|---|---|
| `BAYMAX_USER_NAME` | Name Baymax uses in greetings and prompts | `config.json` → `git config user.name` → Windows user |
| `BAYMAX_MACHINE_NAME` | Machine name shown in Telegram & prompts | `config.json` → `platform.node()` |
| `BAYMAX_WORKSPACES` | Semicolon-separated workspace roots (`Label=C:\path;C:\other`) | `config.json` → existing `~/Projects`, `~/code`, etc. |
| `OPENROUTER_API_KEY` | OpenRouter API key (`sk-or-...`) for live balance telemetry | `config.json` → local `.env` |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from `@BotFather` | `config.json` |
| `OLLAMA_HOST` / `OLLAMA_BASE_URL` | Local Ollama server URL for Baymax's brain | `http://localhost:11434` |
| `BAYMAX_CHAT_MODEL` | Ollama model for chat & triage | `llama3.1:8b` |
| `BAYMAX_CODE_MODEL` | Ollama model for Code Doctor diagnosis | same as `BAYMAX_CHAT_MODEL` |
| `BAYMAX_DASHBOARD_PORT` | Loopback port for Mission Control | `8642` |
| `WIDGET_PERMISSION_WAIT_SECONDS` | How long Claude Code's `PermissionRequest` hook waits for a remote answer (`0` disables, capped at `110`) | `20` |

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
  - Right-click tray icon to open the **Game Companion**, toggle **Avatar Mode** on/off, **Clear finished** sessions, or **Quit**.
  - The tray icon mirrors permission status (green = healthy, red = permission needed).
- **Standalone Mission Control Window (Optional)**: Launch `.venv\Scripts\pythonw.exe companion\dashboard\app_window.py` to open Mission Control in its own native window (or visit `http://127.0.0.1:8642` in your browser while the widget is running).
- **Interactive CLI Chat (Optional)**: Run `.venv\Scripts\python.exe companion\chat.py` to chat directly with Baymax via local Ollama (`/health`, `/water`, `/stretch`, `/fistbump`, `/projects`, `/scan <path>`).
- **Start on Windows Login & Shortcuts (Optional)**:
  - Run `python install.py --autostart` to start the widget on Windows boot (remove anytime with `--remove-autostart`).
  - See `scripts/` for PowerShell helpers (`create_desktop_shortcut.ps1`, `start_baymax.ps1`, `stop_baymax.ps1`, `install_autostart.ps1`).

---

## How remote approvals work

Approving a Claude Code prompt from the popup, the dashboard, or Telegram used to work by bringing the terminal to the front and *typing* the answer into it. That turned out to be unfixable: keystrokes go to whatever has keyboard focus, and on Windows the widget can't tell which window or tab that really is. With several Claude tabs in one Windows Terminal window, or several VS Code windows, the answer could land in a different session — or in an editor. So typing was removed entirely.

Claude Code now gets its answer the same way Antigravity always has — through a file the hook waits for:

1. When Claude Code is about to ask for permission, it runs the widget's **`PermissionRequest`** hook. The hook marks the session as *waiting for permission*, with the full command or file path, and a random per-request id.
2. The popup, game window, dashboard, and Telegram show the prompt. Your click writes `_perm_response_<session>_<id>.json` into `~/.claude/widget-status/`.
3. The hook picks the file up (it checks every 100 ms) and hands Claude Code the decision: **Allow**, **Deny** (Claude is told it was denied from the widget), or **Always** — allow, plus the "don't ask again" rule Claude Code itself suggested for this prompt. Only allow rules, extra working directories, and accept-edits mode are ever echoed back; a mode switch to bypass-permissions never is. **Always** is only on the popup: a one-tap approve from your phone or the dashboard is always a plain allow.

**It falls back to the terminal, never to "allow".** The hook only waits while the widget is actually running (it checks that the process holding `_widget.lock` is alive), and only for a short while. On a timeout, an unreadable or mismatched answer, the widget exiting, or any error at all, the hook says nothing — and Claude Code shows its normal terminal prompt, exactly as if the widget weren't installed. An answer file for an older request, or one that isn't an exact `allow`/`deny`, is ignored.

The wait is **20 seconds** by default; set `WIDGET_PERMISSION_WAIT_SECONDS` (in the environment Claude Code runs in) to change it — `0` turns remote answers off, and values are capped at 110 s because `install.py` gives the hook a 120 s timeout. Short is deliberate: Claude Code's documentation doesn't say whether its terminal dialog is drawn while the hook is still running, so the widget assumes it isn't — if you're sitting at the terminal, a long wait would mean staring at a prompt you can't answer yet.

When a prompt *can't* be answered remotely — the hook timed out, the widget wasn't running when it fired, or the hooks were installed by an older `install.py` — every surface says **"answer in the terminal"** and offers a **Focus terminal** button instead (the same window-focusing as clicking a session row; it never types). If you click Approve just as the hook gives up, you're told it didn't arrive rather than shown a false "Approved".

A running Mission Control window or Telegram bot on its own isn't enough for remote answers: the hook waits only while the widget (`app.py`) is running, since that's what hosts them normally.

### Telegram

The bot token comes from `TELEGRAM_BOT_TOKEN` or `companion/data/config.json`. A new bot is **unpaired** and answers nobody — it never binds to whoever messages it first. To pair your account:

1. Start the widget. It creates a one-time pairing code and writes it to **`companion/data/telegram_pairing_code.txt`** (the log only says where to look, never the code itself).
2. Send the bot `/start <code>` from your own Telegram account, in a private chat.

The code is **single use** (the file is deleted once it's redeemed) and **expires after 10 minutes**. After that, any `/start` the bot receives while still unpaired — or a widget restart — writes a fresh one; a code that is still valid is never rotated, so strangers spamming the bot can't push yours out. Five wrong guesses lock that Telegram account out of pairing until the widget restarts, without affecting yours. The pairing itself is saved in `companion/data/config.json` (without clobbering your other config keys); from then on only that account's taps are honored, and only in a private chat. Approval buttons name the specific pending prompt, so a button tapped late can't answer a newer one.

### Mission Control dashboard

Mission Control is served by the widget at `http://127.0.0.1:8642` (`BAYMAX_DASHBOARD_PORT` to change it), on loopback only. Since it can approve tool calls, being on localhost isn't treated as enough — any web page you visit could otherwise send requests to it. Every request must carry the `127.0.0.1`/`localhost` `Host` header (which defeats DNS rebinding), every API call needs a random token generated fresh on each launch and handed only to the dashboard page itself, and a state-changing request from any other `Origin` is refused. The page can't be framed, and an Approve click is bound to the exact prompt the page showed.

---

## Claude plan-limit badge

The token pills tell you what a *session* has used, but not what your Claude **subscription** has left — and that's the number that actually decides whether the next long task gets throttled. The header therefore carries a second badge next to the OpenRouter one, e.g. `⏱ 5h 62% · 7d 31%`: how much of the rolling 5-hour and weekly limits is used. It turns amber from 70% and red from 90% of the *highest* limit - including the 7-day Sonnet and Opus limits, which the badge text doesn't show (so it can be red while reading `5h 10% · 7d 20%`; the tooltip lists every limit); hover for the plan name and every limit with its reset time (`resets in 2h 14m`), click to refresh. The tray menu mirrors it.

It reads the same OAuth token Claude Code itself stores in `~/.claude/.credentials.json` and asks Anthropic's usage endpoint, at most every five minutes, off the GUI thread (`claude_quota.py`). Nothing is written back and the token is never logged. The badge only exists when it can say something true: with no login, or with an API key (pay-as-you-go has no plan limits), it stays **hidden** rather than showing a placeholder. If the login has expired it shows `⏱ re-login`; if the very first fetch fails (offline, rate-limited) there are no numbers to keep, so it shows a red `⏱ error` badge with the reason in the tooltip (the failure is cached for five minutes before an automatic retry; click to retry now); if a later refresh merely fails, the last known numbers stay up and the tooltip says they're stale. The endpoint isn't a documented public API, so a format change shows up as an error state, never as a crash.

## Recent projects

The widget lists *live* sessions only, so the moment a session ends its project disappears — even though `claude --continue` could pick it straight back up. Under the session rows there is now a small **Recent (N)** section, collapsed by default (the open/closed state is remembered in `_window.json` along with the window geometry). Each row shows the project name and how long ago you last touched it; hover for the full path. Click one to open a new terminal in that folder running `claude --continue` (repeat clicks on the same row within 2 seconds are ignored so a double-click doesn't open two) — Windows Terminal if it's installed, a plain PowerShell console otherwise.

Where the list comes from (`recent_projects.py`): Claude Code keeps a transcript folder per project under `~/.claude/projects` (or `CLAUDE_CONFIG_DIR`). The folder *name* is the path with separators flattened to dashes, and that is lossy — `my-app` and `my\app` encode identically — so decoding it was abandoned. Instead the real path is read from the `cwd` field in the first lines of the newest transcript (only the first 40 lines, and at most 64 KB, of each transcript are read; they can be huge - a transcript whose cwd sits past that is skipped in favour of an older one in the same folder, and a corrupt file only skips itself). Paths are de-duplicated, projects that no longer exist on disk are dropped, and anything with a live session is left out because it's already a row above. The scan is cached for 30 seconds since the UI polls every 2.

Because those paths come from files on disk, they are never spliced into a command string: they're passed as list arguments or as the working directory, with no shell. One wrinkle: Windows Terminal parses `;` on its own command line, and `;` is legal in a folder name, so such a path takes the PowerShell route (`cwd=path`) instead. `claude` is resolved by PowerShell rather than by Windows Terminal because an npm install only provides `claude.cmd`, which Windows Terminal can't launch directly.

---

## Running Tests

```powershell
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\pytest tests/
```

No window appears (`QT_QPA_PLATFORM=offscreen`) and no real permission prompt is triggered: the hook tests drive `hooks/widget_status.py` and `hooks/antigravity_status.py` in-process against a temporary status directory. CI runs the full suite on `windows-latest` across Python 3.10–3.13.

---

## Project Structure

```
Baymax-widget/
  app.py                    # Main entry point, system tray icon, and polling loop
  status_store.py           # Reads and manages session data from disk
  permission_delivery.py    # The one approval path: writes per-request response files
  logging_setup.py          # Rotating log at companion/outputs/baymax.log
  focus_session.ps1         # Win32 script to focus terminal/IDE window (never types)
  install.py                # Installs hooks into Claude Code and Antigravity
  openrouter_credits.py     # OpenRouter balance lookup
  claude_quota.py           # Claude plan-limit (5h / 7d) usage lookup
  recent_projects.py        # Recently used projects + resume-in-terminal launcher
  opencode_sessions.py      # Read-only reader for OpenCode's live session database
  generate_screenshot.py    # Headless generator for documentation screenshots
  requirements.txt          # Widget + companion features
  requirements-dev.txt      # ...plus pytest
  ui/
    avatar_window.py        # Baymax desktop companion roaming the taskbar
    permission_popup.py     # 1-Click floating permission approval dialog
    permission_relay.py     # Runs approvals off the GUI thread
    game_window.py          # Native RPG game companion / missions window
    main_window.py          # Frameless sessions list window
    session_row.py          # Individual session row and badge rendering
    recent_section.py       # Collapsible "Recent" projects list
    style.qss               # Emerald glassmorphic stylesheet
    assets/                 # Official tool logos (Claude, Antigravity, Cursor)
  hooks/
    antigravity_status.py   # Google Antigravity lifecycle hook (stdlib-only)
    widget_status.py        # Claude Code lifecycle + PermissionRequest hook (stdlib-only)
  companion/
    config.py               # User name, machine name, and workspace root resolution
    daemon.py               # Background companion entry point
    chat.py                 # Interactive streaming CLI chat with Baymax (Ollama)
    dashboard/              # Mission Control (FastAPI server, app window, static UI)
    telegram_bridge/        # Telegram bot, pairing, session watcher
    brain/                  # Baymax brain (LangGraph, Ollama client) and SQLite memory
    game/                   # RPG leveling, daily quests, achievements
    health/                 # Circadian sleep, Windows idle ergonomics, cortisol sensors
    scanner/                # Workspace & developer-DNA scanners
    data/                   # config.example.json (local config.json & DBs are gitignored)
    outputs/                # baymax.log (local only, gitignored)
  scripts/                  # Windows shortcut, start/stop, and autostart PowerShell scripts
  tests/                    # Full pytest test suite
  docs/
    screenshot.png          # UI and companion mascot screenshot
```

*(Note: `history.csv`, `companion/data/config.json`, SQLite `*.db` files, and `companion/outputs/` are generated locally at runtime and excluded by `.gitignore`.)*

---

## Contributing

Contributions, bug reports, ideas, and forks are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) and [CLAUDE.md](CLAUDE.md) before opening a pull request — `CLAUDE.md` covers the hard architectural constraints (such as keeping hook scripts stdlib-only and never reintroducing SendKeys typing for approvals).

---

## License

Released under the [MIT License](LICENSE). You are free to use, modify, fork, and distribute this software with attribution.
