# Security Policy

## Supported versions

This is a personal, actively-developed desktop tool. Only the latest commit on
`master` is supported; there are no maintained release branches. Please
reproduce any report against the current `master`.

## Reporting a vulnerability

**Do not open a public issue for a security problem.** Report it privately via
either channel:

- GitHub's [private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
  on this repository (Security tab → "Report a vulnerability"), or
- Email the maintainer (see the git history / repository profile).

Please include: what you did, what happened, the exact version/commit, and any
log lines from `companion/outputs/baymax.log` (scrub tokens first — the log is
rotated and may contain file paths). You can expect an acknowledgement within a
few days. This is a hobby project without a bounty, but valid reports are credited
in the release notes unless you ask otherwise.

## What this tool can do (threat model)

Read this before reporting — several behaviours are deliberate:

- **It approves arbitrary tool calls, including shell commands.** The desktop
  popup, the Mission Control dashboard and the Telegram bot can answer a Claude
  Code / Antigravity permission prompt with *allow*. That is the feature. The
  security question is therefore **who can reach the approve control**, not
  whether approvals exist.
- **Trust boundary = your Windows user account.** Every status file, response
  file and lock lives under `~/.claude/widget-status/`, and every component runs
  as your user. Any process already running as *you* can write those files and
  forge an approval — that is out of scope, because such a process can also just
  run the command directly. This tool does not defend against a compromised local
  account.
- **The approval handshake fails closed.** The Claude Code hook waits only while
  the widget is actually running (it checks the process holding `_widget.lock`),
  only for a bounded time, and only for an exact `allow`/`always`/`deny` echoing
  its own random per-request id. Every other path — timeout, mismatched id, a
  stale file, the widget not running, any error — prints nothing, so Claude Code
  shows its own terminal prompt. It **never** defaults to allow.
- **`Always` is not offered remotely.** A one-tap approve from Telegram or the
  dashboard is always a plain one-shot allow; the standing "`don't ask again`"
  rule is only available from the desktop popup, where you can see the exact
  command.

## Network surfaces

- **Mission Control dashboard** (`http://127.0.0.1:8642`, loopback only). Being
  on localhost is **not** treated as sufficient, because any web page you visit
  could otherwise POST to it. Every request must carry a `127.0.0.1`/`localhost`
  `Host` header (defeats DNS rebinding), every API call needs a random token
  minted fresh on each launch and handed only to the dashboard page, and a
  state-changing request from a different `Origin` is refused. The page cannot be
  framed, and an Approve click is bound to the exact prompt it displayed.
- **Telegram bot** (outbound long-poll; no inbound port). A new bot is
  *unpaired* and answers nobody. Pairing uses a single-use code that expires in
  10 minutes; it is written to `companion/data/telegram_pairing_code.txt` and
  deliberately never logged. Once paired, only that account's taps are honoured,
  and only in a private chat.
- **Third-party APIs** (OpenRouter, AICredits, Anthropic usage): outbound HTTPS
  only, using keys you supply. No server of ours is involved and nothing is sent
  anywhere except to those providers.

## Secrets

- Config lives in `companion/data/config.json` and is **gitignored**; copy
  `config.example.json` to create it. Never commit it, `.env`, `history.csv`,
  or the `*.db` files. Environment variables override config and are the
  recommended place for keys.
- Session summaries can land in a cloud-synced Obsidian vault, so text is
  scrubbed for credential-shaped strings **twice** — in the digest before the
  local model sees it, and again in the model's answer before it is written
  (`companion/session_scrub.py`).
- The Claude plan-limit badge reads the OAuth token Claude Code already stores
  in `~/.claude/.credentials.json`. It is sent only to Anthropic's own endpoint,
  never logged, and never written back.

## Out of scope

- A process running as the same Windows user forging status/response files (see
  above).
- The security of your machine's account, disk encryption, or other local
  malware.
- The third-party tools this integrates with (Claude Code, Antigravity,
  OpenCode, Ollama) — report those to their vendors.
- The read-only OpenCode database reader degrading to "no rows" on a schema
  change; that is intended behaviour, not a vulnerability.
