# CLAUDE.md

Always-on-top Windows desktop widget that shows every live Claude Code CLI
session. README.md documents *what* it does and *why* each design decision was
made, in detail — read the relevant section before changing behavior it
describes. This file covers what you need to work on the code.

## Commands

```powershell
.venv\Scripts\python.exe -m pytest tests/     # tests (447, ~40s, no window appears)
.venv\Scripts\python.exe app.py               # run the widget (console)
.venv\Scripts\pythonw.exe app.py              # run with no console window
C:\Python313\python.exe install.py            # wire hooks into Antigravity (~/.gemini) & Claude (~/.claude)
C:\Python313\python.exe install.py --antigravity  # wire Antigravity hooks only
C:\Python313\python.exe install.py --claude       # wire Claude Code hooks only
```

`install.py` bakes `sys.executable` into the hook commands, so **run it with
the Python you want the hooks to use** — not the venv's. Re-run it after
moving the project folder or switching Python installs; it's idempotent and
backs up config files first.

## Architecture

Processes talking through the filesystem (`~/.claude/widget-status/`):

1. `hooks/widget_status.py` — invoked by Claude Code on 8 hook events. Seven
   are async status writes; `PermissionRequest` is synchronous and its stdout
   is the approve/deny decision (see below).
2. `hooks/antigravity_status.py` — invoked by Google Antigravity on PreInvocation, PreToolUse, PostToolUse, and Stop events.
3. `app.py` + `ui/` — polls the status directory every 2s via `status_store.py`, renders a row per session with official tool source icons (Claude, Antigravity, OpenCode), and coordinates the Rafiq desktop companion avatar (`ui/avatar_window.py`).

`opencode_sessions.py` is the third source and the only one that is not a
hook: OpenCode has no external hook process, so its live sessions are read
read-only from its own SQLite database (`~/.local/share/opencode/*.db`) and
appended by `status_store.get_sessions()`. It must stay a pure reader - a
locked or reshaped database yields no OpenCode rows and must never raise into
the widget's own hook-driven list.

4. `keeper.py` - restarts the widget when it ends, and starts `app.py --takeover` when the source changes (`handover.py` has the protocol, `widget_control.py` what they share). `_off` in the status directory stops both; only the Console and the start/stop scripts change it. **Saving a source file therefore updates the live widget** within seconds, if this checkout is the one it runs from.

`status_store.py` is imported only by the UI side. `focus_session.ps1` is
spawned on row click to foreground a session's terminal or window.

## Hard constraints

**`hooks/widget_status.py` must stay stdlib-only.** It runs under whatever
Python `install.py` was invoked with — usually a bare system install with no
venv and no PySide6. Importing `status_store` or any third-party package
breaks every hook on the user's machine. Duplicating a small helper is the
correct trade here.

**Hooks must never raise or block.** Failures have to be invisible to Claude
Code, so `main()` runs inside a top-level `try/except` and the process always
exits 0. Keep new work inside that guarantee, and keep it fast — hooks run on
every tool call.

**`Stop` and `PostToolUse` are both async hooks and can land out of order.**
This is why `handle_tool_complete()` only touches records already in the
`permission` state: an unconditional write there can arrive after `Stop` and
flip a finished session back to running. Any new handler that writes state
needs the same reasoning.

**The PermissionRequest handler fails to the terminal, never to allow.**
It blocks only while `_widget.lock`'s owner is a live python process, for
`WIDGET_PERMISSION_WAIT_SECONDS` (default 20, capped below install.py's 120s
hook timeout), and prints a decision only for an exact `allow`/`always`/`deny`
echoing its own request id. Every other path prints nothing, so Claude Code
shows its own prompt. While a request is live, tool-start and tool-complete
must not rewrite the record (they're async and land mid-wait) -
`has_live_permission_request()` is their guard (tool-complete still clears it
for its own call's `permToolKey`). Notification is guarded differently: it
never touches a `permission` record whose `alertSource` is
`permission-request`, live or timed out, so the same prompt isn't re-alerted.
The timeout cleanup keeps `updatedAt` unchanged for the same reason (Telegram
dedupes on it). Never reintroduce typing
(SendKeys) as an approval path - it can hit the wrong tab or window.

**In `app.py`, everything that can fail to build comes before
`request_takeover()`, and everything only one process may own (tray icon,
hotkeys, dashboard port, Telegram) comes after it.** The old widget only leaves after
`announce_running()`, sent from inside the event loop; until then it takes the
lock back if the new one dies. Keep that call last. State kept only in memory is lost
on every update unless `collect_state()` passes it on. `keeper.py` and
`widget_control.py` stay stdlib-only (plus `logging_setup`).

**Windows-only, deliberately.** `winreg`, the Toolhelp32 process walk, and the
`AttachThreadInput` focus dance have no cross-platform equivalent here. Don't
add portability shims without asking.

## The status-file contract

The JSON files are the interface between the two processes. Keys are camelCase
on disk (`contextTokens`, `shellPid`, `currentToolDetail`) and snake_case on
the `Session` dataclass — `status_store._load_one()` is the only translation
point, so a new field means editing both sides plus the writer in
`hooks/widget_status.py`.

Files starting with `_` in the status directory are infrastructure, not
sessions: `_widget.lock`, `_keeper.lock`, `_off`, `_running.json`,
`_takeover.json`, `_takeover_reply.json`, `_handover.json`, `_window.json`, `_focus.log`,
`_perm_response_<session>_<requestId>.json`. `get_sessions()` and
`clear_finished()` skip them by prefix — anything new you drop in that
directory must follow the same convention or it'll be parsed as a session.

## Token accounting

The Claude-transcript and OpenCode readers live in `hooks/agent_usage.py`, a
byte-for-byte copy of `engineer-harness/harness_core/agent_usage.py` (stdlib-only,
so the hook constraint above still holds). Never edit the copy: change the harness
file and run `python -m harness_cli sync-usage --target <this repo>` there.
`tests/test_agent_usage_sync.py` enforces it when `ENGINEER_HARNESS_DIR` is set.

Easy to get subtly wrong; all three rules exist because the naive version was
wrong:

- Usage is deduplicated **by message id** — one API message spans several
  transcript lines that each repeat the same usage object, so summing per line
  roughly doubles the count.
- The per-turn total **excludes** `cache_read_input_tokens` /
  `cache_creation_input_tokens` (often 100x the real cost). `contextTokens`
  deliberately **includes** them — it's the size of what gets resent each turn.
- No recorded offset (a resumed session where `UserPromptSubmit` never fired)
  means **skip the token field**, never sum from 0 — that would count the whole
  transcript as one turn.

There are two context figures, and they are not interchangeable:

- `contextTokens` / `context_tokens` — cumulative prompt size across every
  turn. For the Claude and Antigravity hooks this happens to *already* be the
  latest turn's size (`latest_context_size` reads the transcript tail), but
  OpenCode's `session_v2` exposes only running totals, so there it climbs into
  the millions from ordinary use. Rendered as the `Σ` pill, OpenCode rows only.
- `contextWindow` / `context_window` — the **current** window: the latest
  turn's prompt size. OpenCode computes it in `opencode_sessions._latest_context_window`
  from the newest assistant `session_message` row that carries a `tokens`
  block (walking back past interrupted turns that have none); the hooks set it
  equal to `contextTokens`, so hook rows draw a single `ctx` pill. The
  "large context" notification keys off this field, not the cumulative one —
  keying it off the cumulative total would fire on every OpenCode session the
  moment it passed 150k of lifetime traffic.

## Conventions

- **No type annotations** anywhere in this codebase; match that.
- Docstrings and comments explain **why**, not what — usually the wrong
  approach that was tried first and the reason it failed. Preserve that when
  editing; it's the point of them.
- Keep README.md in sync when you change described behavior. It's unusually
  narrative and users rely on it.
- Commits: `type: description` (feat/fix/docs/refactor/test/chore), no
  attribution footer.
- CI runs on windows-latest across Python 3.10–3.13, so hook code must stay
  compatible with 3.10.
