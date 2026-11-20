# Contributing

Thanks for considering a contribution to **AI Sessions Widget & Baymax Companion**!

## Scope

This is a focused, **Windows-only** desktop utility and companion for **Claude Code** and **Google Antigravity**. Known platform quirks and deliberately-accepted tradeoffs (Windows Terminal multi-window focus limits, Win32 focus-steal locks, stdlib-only hooks, and never using SendKeys for approvals) are documented in [CLAUDE.md](CLAUDE.md) and inline next to the code they explain. Please read `CLAUDE.md` before changing hook, status-store, or permission-delivery behavior.

## Setup

```powershell
git clone https://github.com/Riwan000/Baymax-widget.git
cd Baymax-widget
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

See the [Quick Start](README.md#quick-start) section in `README.md` for wiring Claude Code and Antigravity hooks locally, and [Configuration & Personalization](README.md#configuration--personalization-optional) for setting up a local `companion/data/config.json`.

> **Secrets & personal data:** Never commit `companion/data/config.json`, `.env`, `history.csv`, `*.db`, or hardcoded personal names/paths. Use `companion/config.py` and environment variables for anything user-specific.

## Before opening a PR

```powershell
.venv\Scripts\python.exe -m pytest tests/
```

- All tests must pass, including the offscreen Qt tests in `tests/test_ui_render.py` and `tests/test_game_window.py` (`QT_QPA_PLATFORM=offscreen`, no window appears).
- Keep hook scripts (`hooks/widget_status.py`, `hooks/antigravity_status.py`) **stdlib-only** and compatible with Python 3.10–3.13 (CI runs across all four versions on `windows-latest`).
- Add or update tests for any behavior change — see `tests/conftest.py` and existing test modules for fixtures and patterns.
- Match the existing style: comments and docstrings explain *why* a decision was made (especially around Windows quirks — focus-stealing, process-tree walking, PID reuse), not what the code obviously does.
- Update `README.md` if your PR changes user-facing behavior or configuration.

## Reporting bugs

Open an issue with:
- What you expected vs. what happened
- Which tool(s) were running (Claude Code, Google Antigravity, or both) and whether it reproduces with one session or multiple concurrent sessions
- Relevant snippets from `companion/outputs/baymax.log` (and `~/.claude/widget-status/_focus.log` for click-to-focus issues) — double-check that no personal tokens are included

## Pull requests

Keep PRs narrowly scoped — one focused behavior change per PR — and follow `type: description` commit messages (`feat`, `fix`, `docs`, `refactor`, `test`, `chore`).
