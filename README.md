# AI Sessions Widget & Rafiq Companion

A lightweight, always-on-top desktop widget and roaming taskbar companion (**Rafiq**) for Windows that tracks your **Claude Code** and **Google Antigravity** sessions in real time, with 1-click permission approvals, developer health sensors, RPG progression, a local Mission Control dashboard, and an optional Telegram bridge.

![AI Sessions Widget in Emerald theme showing active Claude Code and Google Antigravity sessions, token and context pills, 1-click Permission Popup, and Rafiq companion in waddling, recharge station, and superhero mech armor modes](docs/screenshot.png)

> **Note:** Windows only (Windows 10/11). Built for Claude Code and Google Antigravity. Unofficial community open-source project under the [MIT License](LICENSE), not affiliated with Anthropic or Google.

---

## Features

- **Live Multi-Tool Tracking**: Monitor active sessions across **Claude Code**, **Google Antigravity**, and **OpenCode** side-by-side with official source logos, elapsed turn time, and real-time status (*running*, *thinking*, *editing*, *idle*, *done*, or *waiting for permission*). See [OpenCode sessions](#opencode-sessions) for why OpenCode is read from its own database instead of a hook.
- **Tool Personality Tags**: Dynamic verbs and icons reflect what each session is actively doing (`✏️ Editing`, `⚡ Running`, `📖 Reading`, `🔍 Searching`, `🧠 Thinking`, `💤 Idle`, `✅ Done`).
- **Rafiq Desktop Companion**: A 3D companion roaming your taskbar - a malachite-green robot with an old-TV face: curved glass, scanlines and eyes made of chunky acid-lime pixels. He is pre-rendered in Blender and played back as frames (`ui/avatar_sprites.py`, `ui/assets/rafiq_sprites.zip`), so 3D costs the widget no more than drawing a picture. If that file is missing or damaged, the original hand-drawn 2D Rafiq takes over:
  - **Walking Mode**: Strolls along the taskbar while sessions are open but nothing is running, turning to face you before he changes direction.
  - **Working Mode**: While AI tools are running he types in mid-air facing you for 8 seconds, glancing left and right, then strolls along the taskbar for 12, and repeats.
  - **Alert Mode**: When a session needs approval he suits up: maroon armour plates fly in and snap on from boots to helmet, a rainbow light starts around his screen, and his jets lift him off. He waves with `! !` on his face, flies along the taskbar, and repeats. Once you answer, the armour comes off the same way.
  - **Recharge Station**: Returns to his charging pod when all sessions are idle, sits down and naps plugged in at the ear, with charge bars filling and pixel `Z`s floating out. Climbs out and waves when a new prompt starts.
  - **Clean Matte Speech Bubble**: Deep spruce `#061a14` card with malachite border and downward pointer, showing active task icons and rotating multi-task preview.
  - **Matching Taskbar Icon**: The app icon is that same companion's head, not a lookalike — `ui/assets/rafiq_head.png` is rendered from the same 3D model as his frames, with slightly larger eyes so they stay two eyes at 16px, and `companion/data/rafiq.ico` is rebuilt from it on the next launch whenever it changes. Without that file, `ui/avatar_portrait.py` falls back to drawing the 2D head. The head alone is what survives a 16px taskbar button; the legs and body would be a few grey pixels beneath it. The same head appears in both headers: beside "AI Sessions" in the widget, and as an inlined PNG (`companion/data/rafiq-head.png`, rewritten whenever the `.ico` changes) in Mission Control's page header, which used to draw its own CSS circle-and-dots Rafiq — a second drawing that drifted the same way the old icon did.
- **1-Click Permission Popup**: When any session needs approval (e.g. `git push`, bash commands, gated tools), click Rafiq to open an interactive floating card directly on your desktop:
  - View the whole request, line breaks included; a long one scrolls.
  - Click **Allow**, **Deny**, or **Always** without having to find or switch to your terminal. Allow and Always work once [you have seen the whole request](#you-can-only-approve-what-you-were-shown).
  - **Claude Code**: Answered through Claude Code's own `PermissionRequest` hook — never by typing into a window. See [How remote approvals work](#how-remote-approvals-work).
  - **Google Antigravity**: Communicates decisions directly via atomic response files read by the `PreToolUse` lifecycle hook.
  - Cards auto-dismiss as sessions resolve.
- **Developer Health & Ergonomics Sensors**: Uses Windows idle tracking (`GetLastInputInfo`) to monitor continuous screen focus, 20-20-20 eye-strain reminders, posture & hydration prompts, circadian sleep/wake rhythms, cortisol error-spike detection, and a late-night guard past 1:30 AM.
- **Mission Control Dashboard & Telegram Bridge**: The same live status, health vitals, and remote permission approvals are available from the local Mission Control web dashboard (`http://127.0.0.1:8642` or standalone desktop window) and, once paired, from Telegram buttons on your phone.
- **Local Rafiq Brain & Multi-Source Notes Hub (Optional Ollama)**: LangGraph-powered conversational and Code Doctor assistant with local SQLite developer memory, CLI chat (`companion/chat.py`), and Telegram chat using local Ollama models. Directly indexes and retrieves your notes across **Excalidraw Notes** (`excalidraw-storage.json`), **local Markdown (`.md`) files**, **Notion pages**, and **Rafiq's SQLite Brain** (`developer_notes`, `architecture_ideas`, `code_snippets`, `work_journals`, and `user_facts`) so you can keep adding notes anywhere and ask Rafiq to clear your doubts. It also auto-discovers, with no setup, the notes your other tools already write: **Obsidian vaults** (read from Obsidian's own vault list), **Claude Code memory** (`~/.claude/projects/*/memory/*.md`, skipping the `MEMORY.md` index) and **Google Antigravity** plans and walkthroughs (`~/.gemini/antigravity/brain/<conversation>/*.md`, `.md` only, because those folders also hold tens of thousands of logs). Turn any of them off with `"knowledge_sources": {"obsidian": false, "claude_memory": false, "antigravity": false}` in `config.json`. Matches from every source go into one ranked list, so the most relevant note wins whichever tool it came from. Notes edited in the last week, month or quarter get a small ranking boost, so stale notes fade but still win when they are the only match. Every note Rafiq sees carries its last-edited date. Very long documents get a lower score for words in their body, because otherwise a 200KB file matches almost every question just by containing every common word. Earlier versions filled the brain with a fixed set of starter "architecture ideas" about the widget itself. That seed has been removed, because it was the same for every user and never updated.
- **Click to Focus**: Click any session row in the widget to instantly bring its terminal or IDE window to the foreground.
- **Token & Model Badges**: Clear badges display the active AI model, turn token usage, and context size with multi-tier color alerts (`>100k`, `>150k`, `>200k`). The `ctx` pill shows the **current context window** (the latest turn's prompt size); OpenCode rows add a second `Σ` pill with the cumulative total across every turn, since that session's database exposes only running totals.
- **OpenRouter Balance Tracker**: Real-time cloud credit telemetry displaying remaining OpenRouter balance (e.g. `🪙 $1.02`), usage totals, and low-balance alerts across the mini sessions header, Rafiq Dashboard, Mission Control, and system tray.
- **AICredits Balance Tracker**: The same telemetry for [AICredits](https://aicredits.in) wallets, in rupees (`₹496.06`), with all-time and today's spend, request counts, and token totals in the badge tooltip. The **Rafiq Dashboard** desktop window (tray → Open Rafiq Dashboard 🎮) has an AICredits wallet row next to OpenRouter credits plus a `₹` HUD pill. Needs a management key (`akm-...`); without one the badge stays hidden.
- **Claude Plan-Limit Badge**: `⏱ 5h 62% · 7d 31%` in the header shows how much of your subscription's rolling 5-hour and weekly limits is used, with reset times in the tooltip. See [Claude plan-limit badge](#claude-plan-limit-badge).
- **Antigravity Plan-Limit Badge**: an `AG 4% used` badge in the header shows how much of your Antigravity plan quota the tightest model has used, with credits, worst model and reset time in the tooltip. Hidden while Antigravity isn't running. See [Antigravity plan-limit badge](#antigravity-plan-limit-badge).
- **Recent Projects**: A collapsible **Recent** list under the live rows; click a project whose session ended to reopen it with `claude --continue`. See [Recent projects](#recent-projects).
- **Sound & System Tray Alerts**: Chimes on completed long tasks (`>5s`) or permission requests. The system tray icon glows green normally and turns red when permission is needed.
- **Task History**: Automatically appends completed sessions, duration, model, and token telemetry to a local `history.csv` (gitignored).
- **Emerald Theme**: Dark-green glassmorphism interface styled in deep spruce (`#061a14`) with malachite accents (`#00a86b`).

---

## Prerequisites

- **OS:** Windows 10 or Windows 11 (uses Win32 focus APIs, `winreg`, and `GetLastInputInfo`)
- **Python:** 3.10 – 3.13
- **AI Coding Tools:** [Claude Code](https://docs.anthropic.com/en/docs/claude-code), Google Antigravity, and/or [OpenCode](https://opencode.ai) (none needs to be installed for the widget to run; each just shows up as a row when it is in use)
- **Optional:**
  - [Ollama](https://ollama.com/) with a local model (default `llama3.1:8b`) if you want Rafiq's conversational brain / Code Doctor
  - A Telegram bot token (from `@BotFather`) if you want mobile notifications & remote approvals
  - An OpenRouter API key (`sk-or-...`) if you want live OpenRouter balance tracking

---

## Quick Start

### 1. Clone & Install

```powershell
git clone https://github.com/Riwan000/Rafiq-widget.git
cd Rafiq-widget

# Create and populate the virtual environment
python -m venv .venv

# Option A - full feature set (everything the list above promises):
.venv\Scripts\pip install -r requirements.txt
# Option B - just the widget (available as extras too):
#   .venv\Scripts\pip install .
#   .venv\Scripts\pip install ".[dashboard]"   # + Mission Control
#   .venv\Scripts\pip install ".[telegram]"    # + Telegram bridge
#   .venv\Scripts\pip install ".[brain]"       # + local Rafiq brain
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

Because a failed companion feature doesn't stop the widget, its trace is written to **`companion/outputs/rafiq.log`** (rotating, 1 MB x 3 files), which collects everything the widget process and its companion threads report. Look there first if the dashboard or Telegram bridge doesn't come up. Telegram pairing codes are deliberately never written to it, since logs get pasted into bug reports.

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

Everything works out of the box with zero configuration — Rafiq automatically falls back to your `git config user.name` (or Windows username), your PC's hostname, and any standard project folders under your home directory (`~/Projects`, `~/Desktop/Projects`, `~/code`, `~/src`, `~/dev`).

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
  "aicredits_management_key": "",
  "bot_token": "",
  "proactive": {
    "enabled": false
  },
  "todo": {
    "enabled": false,
    "markdown_path": "",
    "recap_time": "18:30",
    "quick_capture_hotkey": "ctrl+alt+t"
  }
}
```

`todo` turns on the built-in to-do list: quick capture from the tray or a hotkey, items that link to a live session by project name, an automatic carry-over of unfinished work with a "carried Nx" badge, one starred "must-win" per day, an end-of-day recap, and recurring chores. It mirrors everything to a markdown file under your notes hub so the brain indexes your tasks like any other note. Leave `enabled` at `false` to keep it out of the way. See [To-Do List](#to-do-list-optional) below.

`proactive` is the one feature that speaks without being asked: leave `enabled` at `false` unless you want Rafiq to raise at most one suggestion per cooldown window (a stuck session, a project that keeps failing, a long idle stretch), each with an optional one-click action and never acting on its own. See [Proactive Suggestions](#proactive-suggestions-optional) below.

You can also configure any option via environment variables (which take precedence over `config.json`):

| Variable | Purpose | Default |
|---|---|---|
| `RAFIQ_USER_NAME` | Name Rafiq uses in greetings and prompts | `config.json` → `git config user.name` → Windows user |
| `RAFIQ_MACHINE_NAME` | Machine name shown in Telegram & prompts | `config.json` → `platform.node()` |
| `RAFIQ_WORKSPACES` | Semicolon-separated workspace roots (`Label=C:\path;C:\other`) | `config.json` → existing `~/Projects`, `~/code`, etc. |
| `OPENROUTER_API_KEY` | OpenRouter API key (`sk-or-...`) for live balance telemetry | `config.json` → local `.env` |
| `AICREDITS_MANAGEMENT_KEY` | AICredits management key (`akm-...`) for balance + spend telemetry | `config.json` → local `.env` |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from `@BotFather` | `config.json` |
| `OLLAMA_HOST` / `OLLAMA_BASE_URL` | Local Ollama server URL for Rafiq's brain | `http://localhost:11434` |
| `RAFIQ_CHAT_MODEL` | Ollama model for chat & triage | `llama3.1:8b` |
| `RAFIQ_CODE_MODEL` | Ollama model for Code Doctor diagnosis | same as `RAFIQ_CHAT_MODEL` |
| `RAFIQ_EXCALIDRAW_PATH` | Path to local Excalidraw Notes storage JSON | `%APPDATA%\local-excalidraw\excalidraw-storage.json` |
| `RAFIQ_NOTES_DIRS` | Semicolon-separated folders of `.md`/`.txt` notes to index | `companion/data/notes/` + configured workspaces |
| `NOTION_API_KEY` / `NOTION_TOKEN` | Notion integration secret for searching Notion pages | `config.json` (`notion_token`) |
| `RAFIQ_DASHBOARD_PORT` | Loopback port for Mission Control | `8642` |
| `WIDGET_PERMISSION_WAIT_SECONDS` | How long Claude Code's `PermissionRequest` hook waits for a remote answer (`0` disables, capped at `110`) | `20` |
| `WIDGET_NO_SPAWN` | Any non-empty value stops the hooks from launching the widget. Set it when running a hook by hand against a temporary home folder, where the single-instance lock can't see the real widget | unset |

---

## Usage & Controls

- **Click Rafiq**:
  - When sessions need approval, opens the **1-Click Permission Popup** directly above him.
  - Otherwise, toggles the **AI Sessions** window anchored smoothly above his head.
- **Drag Rafiq**: Move him anywhere along your taskbar across multiple monitors with automatic taskbar edge snapping.
- **Click a Session**: Brings that session's terminal or IDE window straight to the foreground.
- **Header Controls**:
  - `▾` / `▸`: Collapse the window to just the title bar, or expand it back.
  - `—`: Hide the window to the system tray.
- **System Tray Icon**:
  - Left-click tray icon to show or hide the widget.
  - Right-click tray icon to open **Mission Control**, toggle **Avatar Mode** on/off, **Clear finished** sessions, or open the Console to turn Rafiq off.
  - The tray icon mirrors permission status (green = healthy, red = permission needed).
- **Standalone Mission Control Window (Optional)**: Launch `.venv\Scripts\pythonw.exe companion\dashboard\app_window.py` to open Mission Control in its own native window (or visit `http://127.0.0.1:8642` in your browser while the widget is running).
  - The window talks to the API server inside the **widget** process, which can still be running older code after an update. The window compares the widget's `/api/ping` source stamp with its own when it opens (line endings don't count), and if they differ it leaves the update to the keeper (below), or, when none is running, restarts the widget by itself behind a short "Updating Rafiq…" page. It first waits for a pending permission request to be answered or expire, because the widget is what delivers the answer. If the new widget exits before it answers, the window starts it once more, and you are only asked to do something if that fails too. Each step is written to `companion/outputs/console.log`.
  - The page it serves is read once, at widget startup, for the same reason: a running server's routes are fixed then, so serving newer markup from disk would advertise endpoints it doesn't have.
- **Always there, until you turn him off**: the only off switch is **Rafiq: On/Off** at the top of the Workspace Console. Off lasts: neither a new session nor a login brings him back until you switch him on again (`scripts/stop_rafiq.ps1` and `scripts/start_rafiq.ps1` do the same). With avatar mode off and no sessions left, the widget used to close itself; it no longer does.
  - A small second process, `keeper.py`, starts the widget again when it ends for any other reason, waiting longer each time if it keeps failing. The two watch each other, so ending just one of them has no effect.
  - **Updates replace him in place.** About three seconds after the last changed file is saved, the keeper starts the new version hidden next to the running one. Only when it has loaded does the old one hand over: position, open windows, focus timer, water count, and which alerts were already sent. The old one stays on screen until the new one is, so there is no gap. A version that can't load is dropped and the old one keeps running until the code changes again. If it fails while taking over, the old one takes its place back. One that fails later is restarted like any crash.
  - An update waits while a permission request, the Screen Assistant, a menu or the add-task field is open, or while you drag him.
  - What the keeper does is written to `companion/outputs/keeper.log`.
- **Interactive CLI Chat (Optional)**: Run `.venv\Scripts\python.exe companion\chat.py` to chat directly with Rafiq via local Ollama (`/notes`, `/note <title> | <text>`, `/excalidraw [page]`, `/excalidraw-note <page> | <text>`, `/search <query>`, `/health`, `/water`, `/stretch`, `/fistbump`, `/projects`, `/scan <path>`).
- **Start on Windows Login & Shortcuts (Optional)**:
  - Run `python install.py --autostart` to start the widget on Windows boot (remove anytime with `--remove-autostart`).
  - See `scripts/` for PowerShell helpers (`create_desktop_shortcut.ps1`, `start_rafiq.ps1`, `stop_rafiq.ps1`, `install_autostart.ps1`).

---

## How remote approvals work

Approving a Claude Code prompt from the popup, the dashboard, or Telegram used to work by bringing the terminal to the front and *typing* the answer into it. That turned out to be unfixable: keystrokes go to whatever has keyboard focus, and on Windows the widget can't tell which window or tab that really is. With several Claude tabs in one Windows Terminal window, or several VS Code windows, the answer could land in a different session — or in an editor. So typing was removed entirely.

Claude Code now gets its answer the same way Antigravity always has — through a file the hook waits for:

1. When Claude Code is about to ask for permission, it runs the widget's **`PermissionRequest`** hook. The hook marks the session as *waiting for permission*, with [every input of the call](#what-a-request-shows), and a random per-request id.
2. The popup, dashboard, and Telegram show the prompt. Your click writes `_perm_response_<session>_<id>.json` into `~/.claude/widget-status/`.
3. The hook picks the file up (it checks every 100 ms) and hands Claude Code the decision: **Allow**, **Deny** (Claude is told it was denied from the widget), or **Always** — allow, plus the "don't ask again" rule Claude Code itself suggested for this prompt. Only allow rules, extra working directories, and accept-edits mode are ever echoed back; a mode switch to bypass-permissions never is. **Always** is only on the popup: a one-tap approve from your phone or the dashboard is always a plain allow.

**It falls back to the terminal, never to "allow".** The hook only waits while the widget is actually running (it checks that the process holding `_widget.lock` is alive), and only for a short while. On a timeout, an unreadable or mismatched answer, the widget exiting, or any error at all, the hook says nothing — and Claude Code shows its normal terminal prompt, exactly as if the widget weren't installed. An answer file for an older request, or one that isn't an exact `allow`/`deny`, is ignored.

The wait is **20 seconds** by default; set `WIDGET_PERMISSION_WAIT_SECONDS` (in the environment Claude Code runs in) to change it — `0` turns remote answers off, and values are capped at 110 s because `install.py` gives the hook a 120 s timeout. Short is deliberate: Claude Code's documentation doesn't say whether its terminal dialog is drawn while the hook is still running, so the widget assumes it isn't — if you're sitting at the terminal, a long wait would mean staring at a prompt you can't answer yet.

When a prompt *can't* be answered remotely — the hook timed out, the widget wasn't running when it fired, or the hooks were installed by an older `install.py` — every surface says **"answer in the terminal"** and offers a **Focus terminal** button instead (the same window-focusing as clicking a session row; it never types). If you click Approve just as the hook gives up, you're told it didn't arrive rather than shown a false "Approved".

#### What a request shows

What you approve is what runs, so the text is the whole request. Every input the tool gets is listed, not just the command or the path: for an edit the old and the new text, for a write the content, for a `Bash` call also its timeout or whether it runs in the background. A switched-off sandbox comes first, with a warning:

```
Bash
【⚠ SANDBOX OFF · dangerouslyDisableSandbox】 true
【command · 2 lines】
│ echo hi # tidy up
│ rm -rf ~/x
【description】 Tidy up
```

It used to be one line, which made that `rm` look like part of the comment. The agent writes these values, so it must not be able to fake a label: `【` and `】` only ever come from the widget. Inside a value they are spelled out (`⟨U+3010⟩`), and so are characters that draw nothing or change the order of the text around them, such as a lone carriage return or a right-to-left override. This also applies to the joiners some emoji are built with. A letter keeps up to three accents or vowel signs, enough for Vietnamese, Hindi or Thai; more would be drawn over the neighbouring lines, so the rest is spelled out too.

A request over 16,000 characters is cut. The command and the path are kept before anything else, long values keep their beginning and end, and the place where text is missing says how much. A request the hook can't read is left to the terminal. Antigravity's requests don't have this format yet: they are still one line, with long commands shortened.

#### You can only approve what you were shown

A long, harmless start can hide what comes after it. So on every surface:

- **A cut request can't be approved**, only denied. The popup, Mission Control, Telegram and Rafiq World leave Approve (and Always) out and say why; the popup and Mission Control offer **Focus terminal** next to Deny. This used to be only a warning beside the buttons. The rule isn't just in the buttons: `permission_delivery.py`, which every answer goes through, refuses too, so a page or a Telegram message from before an update can't get around it. Telegram has room for about 3,000 characters, so it cuts sooner. A request that is only too long for Telegram can still be approved on your PC.
- **A whole request can be approved once its end has been on your screen.** If it fits, that is right away. If it doesn't, Approve stays off until you have scrolled to the end, by mouse or keyboard (End jumps there). You don't have to do it twice for the same request, but a new one starts over. Telegram can't tell whether you scrolled, so there only the first rule applies.

**Deny** always works.

For Claude Code a cut request is no dead end: its own prompt comes up in the terminal when the hook's wait is over. **Antigravity has no such prompt.** If you gate its tools with `AGY_GATED_TOOLS` (off by default), its hook says *deny* when nobody answers within 30 seconds, and it shortens the details of a call to 100 characters. A gated call longer than that can therefore not be approved anywhere, and the surfaces say so instead of sending you to the terminal. Its short descriptions also leave things out without a mark, such as the content of a written file or the full path of a `cd`. The rule above can't notice that, so approve an Antigravity call only if its description is enough for you.

A running Mission Control window or Telegram bot on its own isn't enough for remote answers: the hook waits only while the widget (`app.py`) is running, since that's what hosts them normally.

### Telegram

The bot token comes from `TELEGRAM_BOT_TOKEN` or `companion/data/config.json`. A new bot is **unpaired** and answers nobody — it never binds to whoever messages it first. To pair your account:

1. Start the widget. It creates a one-time pairing code and writes it to **`companion/data/telegram_pairing_code.txt`** (the log only says where to look, never the code itself).
2. Send the bot `/start <code>` from your own Telegram account, in a private chat.

The code is **single use** (the file is deleted once it's redeemed) and **expires after 10 minutes**. After that, any `/start` the bot receives while still unpaired — or a widget restart — writes a fresh one; a code that is still valid is never rotated, so strangers spamming the bot can't push yours out. Five wrong guesses lock that Telegram account out of pairing until the widget restarts, without affecting yours. The pairing itself is saved in `companion/data/config.json` (without clobbering your other config keys); from then on only that account's taps are honored, and only in a private chat. Approval buttons name the specific pending prompt, so a button tapped late can't answer a newer one.

### Mission Control dashboard

Mission Control is served by the widget at `http://127.0.0.1:8642` (`RAFIQ_DASHBOARD_PORT` to change it), on loopback only. Since it can approve tool calls, being on localhost isn't treated as enough — any web page you visit could otherwise send requests to it. Every request must carry the `127.0.0.1`/`localhost` `Host` header (which defeats DNS rebinding), every API call needs a random token generated fresh on each launch and handed only to the dashboard page itself, and a state-changing request from any other `Origin` is refused. The page can't be framed, and an Approve click is bound to the exact prompt the page showed.

---

### Rafiq World

**World**, the last tab of the Workspace Console, shows a 3D view of all your projects in the same window; **← Console** takes you back, and both keep their place. (In a browser, visit `http://127.0.0.1:8642/world`.) The projects stand on a floating island that grows as you add more. The sky follows your PC's clock: the sun rises at 6:00 and sets at 18:30, then the moon and stars come out. Rafiq doesn't look up where you are, so those times are the same all year (`SUNRISE` and `SUNSET` in `companion/dashboard/static/world/daylight.js` change them). Each project is a building. Its construction stage is the project's engineer-harness stage: a staked-out plot at stage 1, a blueprint at 4, a steel frame at 6, floors going up at 7, a finished building with trees at 9. A project without harness data is drawn at stage 7 and its label says "stage assumed". Lit windows mean a session is working there (from stage 7, when there are windows to light); at any stage the beacon takes the colour of what the session is doing. Drag to turn, scroll to zoom, click a building to fly to it and open its card (and its agent, if it has only one or one needs approval), and press Esc for the overview.

A project that needs your approval has an alarm light on its building in place of the beacon: a red lamp that blinks, sweeps two beams round and turns the ground red. It grows as you zoom out, so you can spot it from the overview. All alarms blink together, about once a second, which is well below the rate that can trigger seizures. Agents on the plaza get one there. With reduced motion turned on in Windows it is lit without blinking.

The **project card** shows the project's stage, roughly how many tokens it used today and in total, when somebody last worked there, and up to four of its agents with what each is working on. **Open folder** shows the project in Explorer and **Open terminal** opens a new terminal window there. The page only sends the project's id; which folder that is, Rafiq looks up itself. Folders on network drives can't be opened this way.

When a project reaches a new harness stage, the World celebrates for twelve seconds: fireworks that light up the island at night, confetti cannons with streamers, balloons and a trophy on a podium, and its robots dance in party hats, except one that waits for you or has stopped replying. A message says which project it was; click it to go there. When several get there at once, three celebrate at a time. Rafiq remembers the stage you last saw (`companion/data/world_seen.json`), so a stage reached while the World was closed is celebrated the next time you open it. A project without harness data has no stage to reach, so it never gets one, unless you set its stages yourself (see below). Smaller, but for everyone: a robot that finishes a task of a minute or more gets a handful of confetti, if the World is open. With reduced motion there are only a still trophy, party hats and the message.

Each live session is a robot in front of its building, the same character as the desktop companion, painted in the colour of its tool. Claude Code is terracotta, OpenCode is cyan, Antigravity is blue; nothing else about it changes with the tool, and the **Agents** panel names each one. Its screen shows the state:

| Screen | State |
|---|---|
| Two lime eyes, blinking, while it hammers | running a tool |
| Three blue dots | thinking |
| Yellow eyes above a line of text, holding a crate | editing files |
| `!` on red, arms waving | needs your approval |
| Green tick, hopping | done |
| Eyes closed, asleep in its charging dock | idle |
| `?` on a grey robot | no reply for a while |

A building shows up to four robots; its label says how many more there are, and a session waiting for approval is always among the four (unless four others are waiting too). Sessions outside any known project stand on the plaza in the middle. With reduced motion turned on in Windows, the robots hold still and only their screens change.

The **Agents** panel on the right lists every live agent by project, with those needing your approval on top. Click one to fly to it and open its details: how large its context is, when it started, and **Go to its window**, which brings its terminal forward (not offered when Rafiq doesn't know the window, as with OpenCode). The red counter at the top takes you straight to an agent that is waiting. While your pointer is over the panel the list holds its order and the open agent stays put, even when others start or end above it. If it does have to move, Approve and Deny switch off for a second, so a click can't land on them by accident. **Hide agents** gives the whole window to the world.

An agent waiting for approval shows its [whole request](#what-a-request-shows) (a file edit with its old and new text), with **Approve** and **Deny** below it. As everywhere, [you can only approve what you were shown](#you-can-only-approve-what-you-were-shown): **Approve** stays off until you have scrolled to the end of a long request, and isn't offered when the text was cut. The answer only counts for the text on screen: if the agent has moved on to another request, the click is refused and the new text is shown instead. When Rafiq is no longer able to pass the answer on, the panel says to answer in the terminal. "Always allow" stays in the desktop popup and the terminal.

The building's style shows the project's type: a startup is a glass tower with neon corners and a roof terrace, a client a stone office with columns and a flag, a side project a brick workshop with a tiled roof and a chimney, research a low lab with a dome and a dish, and a portfolio a glass-fronted gallery with a billboard. A project whose type isn't set gets a green block with a balcony. While a session is working about two thirds of the rooms are lit, and you can see into them. The chimney only smokes, the dish only turns and the flag only waves while a session there is working or waiting for your approval.

The crates beside a building are the tokens the project has used in total: the first crate is there from the first token, two mean 2,000, and each one after that means twice as many again (11 crates is about a million), up to 20. One crate per million would leave most projects with none. New crates drop in as the total grows. As on the label, it is an estimate: projects whose folders have the same name share a total.

Buildings keep their place: new projects are added at the edge and never move existing ones. Set a project's type, stage or name, or hide it, in `companion/data/world.json`:

```json
{"projects": {"C:/code/shop": {"type": "client", "stage": 5, "displayName": "Shop"}}, "hideProjects": ["C:/code/scratch"]}
```

World shares the Workspace Console's window and process. It used to have its own, because the Console ran Chromium with GPU compositing off to prevent black flashes, and 3D runs at about 5 fps that way. Compositing is on now, and the surface under the pages is painted in the app's own green, so a moment without a picture isn't black. The first time you maximise the window after opening it can still flash black briefly. World is loaded the first time you open it. It is built to leave your PC to your projects: it draws at up to 60 fps while you move or zoom the camera (a little less sharply if your PC can't keep up, and in full again as soon as you stop), 30 for the seconds a celebration lasts, 15 while only robots or clouds move, 5 (15 during a celebration) when another window has focus, not at all while minimised or while you are in the Console, and stops between updates when nothing is moving. Clouds drift only for 10 seconds after you last touched the window, so they never keep it drawing by themselves. After 5 minutes out of sight the World is unloaded and gives its memory back; it loads again when you return, with the camera back at the overview. The grass, worn paths and rock layers are worked out while drawing instead of being stored as pictures, which keeps graphics memory low. **Eco** turns off the clouds, shadows and blades of grass, and draws fewer pixels. It switches on by itself on battery, unless you have chosen for yourself; that choice lasts until you close the window. `QTWEBENGINE_CHROMIUM_FLAGS` overrides the window's flags.

Three.js is included in `companion/dashboard/static/world/`, so the page loads nothing from the internet. To look at the page with made-up projects, or measure it, run `python tests/world_probe.py --projects 100 --shot world.png` (`--hour 18.5` shows another time of day, `--celebrate 1` sets off a celebration, `--memory` measures memory too). The islands are generated in Blender by `tools/world3d/build_island.py` and stored next to the page as `.glb` files; if one can't be loaded, a plain island is drawn instead. The buildings, trees and crates come from `tools/world3d/build_buildings.py`, one file per project type, loaded only when a project of that type has walls (stage 7); until then, or if the file can't be loaded, a simpler building of the same type stands in. Small parts such as railings and leaves are drawn only when the camera is close. The robots come from `tools/world3d/build_rafiq.py` in the same way: the companion with a tenth of his triangles, so a crowd of them stays cheap, and plain robots stand in if his file can't be loaded. The alarm light, trophy, party hats, cannons and balloons come from `tools/world3d/build_signals.py`; without its file the alarm is a plain red ball that blinks the same way.

## Claude plan-limit badge

The token pills tell you what a *session* has used, but not what your Claude **subscription** has left — and that's the number that actually decides whether the next long task gets throttled. The header therefore carries a second badge next to the OpenRouter one, e.g. `⏱ 5h 62% · 7d 31%`: how much of the rolling 5-hour and weekly limits is used. It turns amber from 70% and red from 90% of the *highest* limit - including the 7-day Sonnet and Opus limits, which the badge text doesn't show (so it can be red while reading `5h 10% · 7d 20%`; the tooltip lists every limit); hover for the plan name and every limit with its reset time (`resets in 2h 14m`), click to refresh. The tray menu mirrors it.

It reads the same OAuth token Claude Code itself stores in `~/.claude/.credentials.json` and asks Anthropic's usage endpoint, at most every five minutes, off the GUI thread (`claude_quota.py`). Nothing is written back and the token is never logged. The badge only exists when it can say something true: with no login, or with an API key (pay-as-you-go has no plan limits), it stays **hidden** rather than showing a placeholder. If the login has expired it shows `⏱ re-login`; if Anthropic answers HTTP 429 it shows `⏱ rate limited` and backs off for fifteen minutes instead of hammering the limit; any other first failure (offline, provider change) has no numbers to keep, so it shows a red `⏱ error` badge with the reason in the tooltip (cached for five minutes before an automatic retry; click to retry now); if a later refresh merely fails, the last known numbers stay up and the tooltip says they're stale. The endpoint isn't a documented public API, so a format change shows up as an error state, never as a crash.

## Antigravity plan-limit badge

Antigravity enforces its own plan quota (prompt/flow credits and per-model usage). The header carries a compact badge next to the Claude one, e.g. `AG 4% used`, showing the used percentage of the **tightest** model in Antigravity's quota table. It turns amber when 30% or less is left, red when 10% or less is left. Hover for the plan name, worst model and its used/left percentages, prompt and flow credits, and how long until the next reset; click to refresh. The tray menu mirrors it.

The data comes from the Antigravity language server already running on your machine, not a cloud API. Each server writes `hub_<httpPort>.json` (pid, loopback port, CSRF token) under `~/.gemini/antigravity/daemon/`; the widget reads the newest valid file, posts an empty request to `GetUserStatus` on `127.0.0.1` with the file's `x-codeium-csrf-token` header, and parses the same plan numbers the Antigravity UI shows (`antigravity_quota.py`). Stale discovery files are common, so candidates are tried newest-first and unreachable ports are skipped. The CSRF token is re-read on every fetch, sent only to loopback, and never logged or included in errors; redirects are refused. Nothing is written to Antigravity's files. When Antigravity isn't running the badge stays **hidden**; a rejected token shows `AG re-auth`; other failures without cached numbers show a red `AG error` with the reason in the tooltip, while later refresh failures keep the last known numbers marked stale. Refreshes run off the GUI thread at most once a minute.

## AICredits balance badge

AICredits bills a prepaid rupee wallet, so the header carries a second badge next to the OpenRouter one showing the wallet balance, e.g. `₹496.06`. Hover for spend (all-time and today), request counts and token totals; click to refresh, right-click for a menu with the dashboard link and the key dialog. The tray menu mirrors it.

Two things explain the shape of this feature. First, AICredits splits its API: an inference key (`sk-live-...`) can only read `GET /v1/credits`, the bare balance, while spend and request history live behind a **management key** (`akm-...`, scopes `wallet:read usage:read transactions:read`) on `/api/v1/mgmt/*`, created under Dashboard → Management API. With only an inference key the badge shows the balance and the tooltip says what's missing rather than pretending the rest is zero. Second, the header is 340px wide and already holds three badges, so the badge **hides itself entirely when no key is configured** — the OpenRouter badge can afford to show a placeholder, this one can't. The Management API is beta, so every field is parsed defensively (`aicredits_credits.py`), and `python aicredits_credits.py --models --daily --requests 10 --transactions` prints the same data as a CLI table for scripting or checking what the API returned.

## OpenCode sessions

OpenCode (the desktop app and the CLI) gets its own rows next to Claude Code and Antigravity, with the same badges, tool verbs, token/context pills and model pill.

It is read, not hooked. OpenCode has no external hook process the widget can wire into — its plugin API runs inside OpenCode's own server — so `opencode_sessions.py` polls the SQLite database OpenCode already keeps (`~/.local/share/opencode/opencode.db` and `opencode-local.db`, or `OPENCODE_STATUS_DB`) once every couple of seconds, strictly read-only. A row is *running* while OpenCode's current execution started more recently than its last idle, and its tool verb comes from the newest tool call in the session. Sessions untouched for 15 minutes drop out of the list, the same window the hook records use.

Because it is only a reader, it degrades quietly: a locked database, a schema change in a future OpenCode release, or a missing file means no OpenCode rows that poll — never an error row and never a broken widget. It also means there is **no remote approval** for OpenCode yet; permission prompts are answered in OpenCode itself.

Closing a tab in the desktop app removes its row on the next poll. OpenCode's session table doesn't record when a tab closes, and it even bumps `time_updated` on old sessions when it loads them, so the 15-minute activity window alone kept closed tabs on screen. The reader therefore also checks the desktop app's own tab state (`%APPDATA%\ai.opencode.desktop[.dev]\drafts.sqlite`, read-only; override with `OPENCODE_DESKTOP_STATE_DB`). A session the app has shown but no window still has open gets hidden. Sessions the app has never shown, such as TUI or CLI runs, still use the time window. If that file can't be read, nothing is hidden.

One consequence shows up in the token pills. OpenCode's session table stores only *running totals* for input and cache reads, so a long session sums into the millions even though no single turn was anywhere near that — the widget shows this as the `Σ` pill. The `ctx` pill next to it is the real **current window**: the newest assistant turn's prompt size (input + cache read + cache write), read from the session's message rows. Claude and Antigravity report the current window directly, so for those rows the two figures coincide and only one pill is drawn.

## Recent projects

The widget lists *live* sessions only, so the moment a session ends its project disappears — even though `claude --continue` could pick it straight back up. Under the session rows there is now a small **Recent (N)** section, collapsed by default (the open/closed state is remembered in `_window.json` along with the window geometry). Each row shows the project name and how long ago you last touched it; hover for the full path. Click one to open a new terminal in that folder running `claude --continue` (repeat clicks on the same row within 2 seconds are ignored so a double-click doesn't open two) — Windows Terminal if it's installed, a plain PowerShell console otherwise.

Where the list comes from (`recent_projects.py`): Claude Code keeps a transcript folder per project under `~/.claude/projects` (or `CLAUDE_CONFIG_DIR`). The folder *name* is the path with separators flattened to dashes, and that is lossy — `my-app` and `my\app` encode identically — so decoding it was abandoned. Instead the real path is read from the `cwd` field in the first lines of the newest transcript (only the first 40 lines, and at most 64 KB, of each transcript are read; they can be huge - a transcript whose cwd sits past that is skipped in favour of an older one in the same folder, and a corrupt file only skips itself). Paths are de-duplicated, projects that no longer exist on disk are dropped, and anything with a live session is left out because it's already a row above. The scan is cached for 30 seconds since the UI polls every 2.

Because those paths come from files on disk, they are never spliced into a command string: they're passed as list arguments or as the working directory, with no shell. One wrinkle: Windows Terminal parses `;` on its own command line, and `;` is legal in a folder name, so such a path takes the PowerShell route (`cwd=path`) instead. `claude` is resolved by PowerShell rather than by Windows Terminal because an npm install only provides `claude.cmd`, which Windows Terminal can't launch directly.

---

## Session summaries (the brain fills itself)

Rafiq's SQLite brain used to stay empty unless you typed `/note`, even though the real record of what you did lives in the transcripts your tools already write. The **session learner** (`companion/session_learner.py`) closes that gap: when a Claude Code or Google Antigravity session goes quiet, a **local Ollama** model writes a short note about the burst of work (**Worked on**, **Files**, **Decisions**, **Gotchas**, under a one-line title) and saves it in two places - Rafiq's `developer_notes` table, which his knowledge search already reads, and your Obsidian vault. It never calls a paid model: the only model it can reach is the local Ollama one in `companion/brain/llm.py`, and if Ollama isn't running it just waits and tries again on the next tick.

**Why scan transcripts and not use hooks.** The hooks run on every tool call and have to stay stdlib-only and instant, so the learner changes none of them. It reads `~/.claude/projects/<project>/<session>.jsonl` (top level only; the `subagents/` folders are already described in their parent's transcript) and `~/.gemini/antigravity/brain/<conversation>/.system_generated/logs/transcript.jsonl` (not `transcript_full.jsonl` or `chunks/`, which repeat it).

**Why "idle" ends a burst.** There's no end-of-work event, so a burst is a transcript whose file hasn't changed for `idle_minutes` (default 20) *and* whose live status file in `~/.claude/widget-status/` doesn't say `running` or `permission` - a long `Bash` command leaves the transcript untouched while the session is plainly busy, and summarizing it mid-command would split one piece of work in two. A missing status file (they are deleted after 15 minutes) counts as fine. Only one burst is summarized per 60-second tick so a backlog never pins the GPU, and a burst with fewer than two prompts and no file edits is skipped as a one-off question.

**Each summary covers only what's new.** Progress is a byte offset per transcript, advanced only to the last complete line (a half-written line is never parsed). A fingerprint of the file's first 4 KB notices a rewritten file and restarts from zero. Antigravity could not use its `step_index` as the marker - it is *not* monotonic in real transcripts (a rewound conversation restarts at a lower number), so both tools share the offset scheme. Resuming a Claude session copies its old history into a new file with the same prompt ids, so every summarized prompt is remembered globally (`session_learn_seen`) and a replayed turn is dropped together with the assistant work that followed it. Compaction (`/compact`) appends a boundary entry and a synthetic "This session is being continued..." prompt; both are skipped. Transcripts bigger than 4 MB are read head plus tail rather than all at once.

**No history backfill.** On first run the learner records the time in the profile key `_session_learner_enabled_at` and ignores anything older, so switching it on doesn't mass-summarize months of work (and spend your GPU on it).

**Crash safety.** The note, the "seen" prompt ids and the new offset are written in one SQLite transaction. A crash between the note and the offset therefore can't produce a duplicate or lose a burst. The Obsidian file's name comes only from the burst's first timestamp and the session id (never the wall clock), and a retry reuses an existing note of that name even if the derived project label changed meanwhile, so a retry overwrites instead of leaving a twin. A burst that reaches the model ends the tick whether or not it succeeds, and a failing model, a truncated answer or a locked database backs that session off for 10 minutes instead of re-running it every minute. A trivial burst (a lone question, no edits) still counts as summarized: if real work starts after a long gap, that opening question is not carried into the later note.

**Which model.** `is_ollama_available()` only proves the daemon answers, and the chat default `llama3.1:8b` 404s on a machine that pulled something else. The learner therefore uses `session_summaries.model` or `RAFIQ_CHAT_MODEL`/the default if installed, otherwise the first installed non-embedding model, and pauses quietly (one log line, no repeating traceback) if there is none. It only changes the learner's own choice; Rafiq chat still uses the configured default model, so on such a machine set `RAFIQ_CHAT_MODEL` for chat. Reasoning models are called with `think: false` (retried without it on an HTTP 400), any `<think>` text left in an answer is removed with its content, and a reply cut off by the token cap (`done_reason == "length"`) is retried once with a bigger budget and never saved half-written.

**Project label.** Working folders and edited files vote for their repo root (nearest `.git`, else `pyproject.toml`/`package.json`/... that exists on disk, never the home folder). If nothing is on disk any more, the most common working folder or the common ancestor of the edited files is used with generic folders (`src`, `components`, ...) stripped. Home-folder prefixes such as `file:///c:/Users/<name>/` are rewritten to `~/` in the digest.

**Secrets.** Summaries can end up in a cloud-synced vault, so `companion/session_scrub.py` redacts credential-shaped text twice: in the digest *before* the model sees it, and again in the model's answer before anything is written. It covers vendor token prefixes (Anthropic, OpenRouter, OpenAI-style `sk-`, GitHub, Slack, AWS, Google, Stripe), JWTs, Telegram bot tokens, private-key blocks, `scheme://user:pass@` URLs, `Bearer`/`Authorization` headers, `NAME=value` environment lines, `password`/`token`/`secret`/`api_key` assignments, and any opaque 24+ character run that mixes letters and digits. Assignments are caught in quoted JSON/YAML form too (`"api_key": "..."`, any value length, except `true`/`null`/short integers), and base64 with `/` and `+` (an AWS secret key) counts as one run while ordinary file paths with word-like segments survive. It keeps snake/kebab-case identifiers, but UUIDs and 40-hex strings only in context: kept after a git word (`commit`, `sha`, `rev`...) or as a path segment, redacted when they follow key/token/secret/password/auth words (Heroku keys are UUIDs), and kept when nothing around them says "key"; 32/64-hex runs are always redacted. It deliberately over-redacts the rest - `tokens: 450` survives but a path component like `media_1794739581736_8426a805` doesn't. Shell commands are reduced to the executable name (`git`, `pytest`) before they get anywhere near the digest, since arguments and `export` lines are where keys leak. The model's answer is also stripped of images (inline, reference-style and nested-bracket alt text, plus `[1]: https://...` definitions), raw HTML, `<iframe>`, Obsidian embeds, Templater `<% %>` tags and `dataviewjs` fences, and link URLs are dropped - an image URL is fetched the moment a note is opened, and Dataview/Templater code would run.

**Obsidian output.** One file per burst: `<vault>/<folder>/<project>/<YYYY-MM-DD> <HHMM> <session8>.md`, with frontmatter (date, time, tool, project, session). The vault is `session_summaries.obsidian_vault` if set, otherwise the only vault in Obsidian's own registry; if you have several registered and none configured it writes no vault note rather than guess (SQLite still gets the summary). The summaries folder is excluded from the Obsidian scan of the knowledge hub, because those same notes are already in `developer_notes` and would otherwise come back twice. Ollama is called with `num_ctx=8192` - without it Ollama's 2-4K default window silently drops the start of a long prompt, which is the system prompt.

```json
"session_summaries": {
  "enabled": true,
  "idle_minutes": 20,
  "tools": ["claude", "antigravity"],
  "model": "",
  "obsidian_vault": "",
  "obsidian_folder": "Rafiq Sessions"
}
```

---

## To-Do List (optional)

A to-do list that lives in the widget instead of a separate app, so the things you meant to do are next to the work that shows you forgot them. Ready in one line of config:

```json
"todo": {
  "enabled": false,
  "markdown_path": "",
  "recap_time": "18:30",
  "quick_capture_hotkey": "ctrl+alt+t"
}
```

**Quick capture.** Add a task from the tray (**Add Task…**) or the global hotkey without opening anything first, and from Telegram with `/todo <text>`. Zero-friction capture is the whole point - a to-do list you have to go find is one you stop using.

**Carry-over, not silent rot.** Unfinished items roll forward to today automatically, each wearing a `carried Nx` badge. The badge is deliberate: it pushes you to finish the task or drop it, rather than letting a stale list pile up unnoticed. Carrying is guarded to happen at most once per day, so a task can't inflate its own count.

**One must-win a day.** Star a single item as the day's must-win; it pins to the top of both the list and the markdown mirror. Starring a second item clears the first, so the list always names the one thing that actually mattered.

**Session-linked.** Give an item a project name and it surfaces in the session row and tooltip while a session for that project is live, then can be checked off when the session ends. The list knows what you're doing.

**Recurring chores.** Mark an item `daily`, `weekdays`, or `weekly`. Completing it re-lists it for its next occurrence instead of closing it out, so standups and reviews never have to be retyped.

**End-of-day recap.** Once a day, at `recap_time`, a single tray toast closes the loop: what you finished, what carried, and tomorrow's must-win. Closure is what makes a list motivating rather than nagging.

**Markdown mirror (indexed by the brain).** Every change is written to `todo.md`. By default that lands in `companion/data/notes/`, which the knowledge hub already scans, so Rafiq can answer "what's on my plate?" from a note like any other. Set `markdown_path` to point it into an Obsidian vault or elsewhere; the export is **one-way** and hand-edits are overwritten, because SQLite stays the source of truth (the UI and the session poller write from two threads, and a file-as-database loses writes on a collision).

Everything is off until `enabled` is `true`. Like every companion feature, failures are swallowed into the log - a bad markdown path or a locked database can never take down the widget.

## Proactive suggestions (optional)

Everything else in Rafiq reports state when you look at him. This is the one component that speaks first. `companion/proactive.py` watches for a moment worth interrupting you about and raises a single, actionable suggestion on its own - the difference between a dashboard with a mascot and a companion that actually initiates.

It is **off by default** and opt-in through `config.json`:

```json
"proactive": {
  "enabled": false
}
```

**What it reads.** Only signals that already exist - the live session status files, the health sensor's error-spike detector (which fires at three errors in ten minutes), and Windows idle time. It adds no hooks and changes none of them, so the stdlib-only/fast hook contract is untouched.

**What it raises.** A few deliberately conservative rules: a session that has sat idle for half an hour while another is busy (looks forgotten), a project that keeps failing (offers a one-click diagnosis by reusing the health sensor's spike detector rather than re-counting errors), and a long idle stretch. At most **one suggestion per 20-minute cooldown window**, and the same observation won't repeat inside 90 minutes.

**It never acts on its own.** Each suggestion is text plus an optional one-click action; you decide. Silent autonomy that runs commands was rejected for the same reason SendKeys approvals were - the widget can't reliably tell what has focus or what you meant. Suggestions surface on the tray exactly like a health alert, so no new UI surface is introduced. Every failure is swallowed into the log, so a bad rule can never take down the widget.

## Personal OS (local project firewall & handoffs)

`companion/personal_os.py` layers a lightweight Personal OS directly onto the existing SQLite database (`companion/data/developer_profile.db`), local Ollama router (`companion/brain/llm.py`), and Mission Control dashboard — with zero paid external services.

- **Project Firewall:** Tracks projects across `active`, `maintenance`, `incubation`, and `archived`. At most **3 projects** can be `active` at once; promoting a 4th returns a conflict unless you explicitly swap one out ("one enters, one leaves"). Project records store normalized `repo_path`, `project_type` (`startup` / `client` / `side` / `research` / `portfolio` / `default`), and read-only engineer-harness stage detection (`.engineer-harness.json` / `state.json`, never written to).
- **Time-boxed parking:** Projects and deferred ideas accept `parked_until` (`YYYY-MM-DD`) and `park_reason`. Parked items stay out of your daily view and surface only once their wake-up date arrives for Sunday review.
- **Priority engine:** Extends `todo_items` with additive `impact`, `alignment`, `urgency`, `effort`, and `blocker` fields (`(Impact × Alignment × Urgency) / Effort`) and surfaces 1 primary outcome + up to 2 supporting tasks (blocked items kept separate).
- **One-way Markdown mirrors:** Writes `OPERATING_RULES.md`, `PROJECT_REGISTRY.md`, `INBOX.md`, and `projects/<slug>/STATE.md` under `companion/data/notes/personal_os/` so any AI agent (Claude Code, Antigravity, OpenCode) can read current state directly from disk.
- **Optional local Ollama helpers (`companion/personal_os_llm.py`):** Drafts idea triage and session handoffs (`phi3:3.8b`), bounded YAML task contracts (`qwen2.5-coder:7b`), and weekly reviews (`llama3.1:8b`). Everything falls back cleanly to deterministic templates when Ollama is offline.
- **CLI & Dashboard:** Use the **Personal OS** tab in Mission Control (`/api/os/*`, behind `LocalOnlyGuard`) or the standalone CLI:

```powershell
.venv\Scripts\python.exe scripts\pos_cli.py status
.venv\Scripts\python.exe scripts\pos_cli.py project-add HireHoo --state active --lane primary --type startup
.venv\Scripts\python.exe scripts\pos_cli.py park inferly --until 2027-01-15 --reason "After HireHoo pilot"
.venv\Scripts\python.exe scripts\pos_cli.py capture "Voice inbox" --ai
.venv\Scripts\python.exe scripts\pos_cli.py handoff hirehoo --notes "Sent 10 outreach messages" --ai
.venv\Scripts\python.exe scripts\pos_cli.py contract 1 --ai
.venv\Scripts\python.exe scripts\pos_cli.py due
.venv\Scripts\python.exe scripts\pos_cli.py review --ai
```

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
Rafiq-widget/
  pyproject.toml            # Deps (minimal core + optional extras), metadata
  SECURITY.md               # Vulnerability reporting + threat model
  app.py                    # Main entry point, system tray icon, and polling loop
  status_store.py           # Reads and manages session data from disk
  permission_delivery.py    # The one approval path: writes per-request response files
  logging_setup.py          # Rotating log at companion/outputs/rafiq.log
  focus_session.ps1         # Win32 script to focus terminal/IDE window (never types)
  install.py                # Installs hooks into Claude Code and Antigravity
  openrouter_credits.py     # OpenRouter balance lookup
  claude_quota.py           # Claude plan-limit (5h / 7d) usage lookup
  antigravity_quota.py      # Antigravity plan/model quota lookup (local language server)
  recent_projects.py        # Recently used projects + resume-in-terminal launcher
  opencode_sessions.py      # Read-only reader for OpenCode's live session database
  generate_screenshot.py    # Headless generator for documentation screenshots
  requirements.txt          # Widget + companion features
  requirements-dev.txt      # ...plus pytest
  ui/
    avatar_window.py        # Rafiq desktop companion roaming the taskbar
    avatar_sprites.py       # Plays the pre-rendered 3D Rafiq (assets/rafiq_sprites.zip)
    avatar_portrait.py      # The 3D head for the app icon and headers (2D fallback)
    permission_popup.py     # 1-Click floating permission approval dialog
    permission_relay.py     # Runs approvals off the GUI thread
    main_window.py          # Frameless sessions list window
    session_row.py          # Individual session row and badge rendering
    recent_section.py       # Collapsible "Recent" projects list
    style.qss               # Emerald glassmorphic stylesheet
    assets/                 # Official tool logos (Claude, Antigravity, OpenCode, Cursor)
  hooks/
    antigravity_status.py   # Google Antigravity lifecycle hook (stdlib-only)
    widget_status.py        # Claude Code lifecycle + PermissionRequest hook (stdlib-only)
  companion/
    config.py               # User name, machine name, and workspace root resolution
    session_learner.py      # Idle-session summaries -> SQLite brain + Obsidian (local Ollama)
    session_parsers.py      # Claude / Antigravity transcript readers and digests
    session_scrub.py        # Secret redaction and Obsidian-safe output
    session_vault.py        # Vault resolution and atomic note writes
    daemon.py               # Background companion entry point
    chat.py                 # Interactive streaming CLI chat with Rafiq (Ollama)
    dashboard/              # Mission Control (FastAPI server, app window, procedural app icon)
    telegram_bridge/        # Telegram bot, pairing, session watcher
    brain/                  # Rafiq brain (LangGraph, Ollama client) and SQLite memory
    health/                 # Circadian sleep, Windows idle ergonomics, cortisol sensors
    scanner/                # Workspace & developer-DNA scanners
    data/                   # config.example.json (local config.json & DBs are gitignored)
    outputs/                # rafiq.log, console.log (local only, gitignored)
  keeper.py                 # Keeps the widget running and swaps in new versions
  handover.py               # Passes state and the screen from the old widget to the new one
  widget_control.py         # On/off mark, locks and source stamp they all share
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
