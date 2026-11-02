"""The one place that turns a user's approve/deny choice into an answer for a
session waiting on a permission prompt.

Every surface that can approve a tool call (desktop popup, game window,
Mission Control dashboard, Telegram buttons) goes through deliver(). Before
this module existed each surface carried its own copy of the delivery code and
they had drifted apart: the popup typed the raw choice token while the others
always typed y/n (wrong for numbered menus), one wrote the Antigravity response
file non-atomically and unguarded, and all of them fired send_permission.ps1
blind - a FOCUS_DENIED or NOT_FOUND looked exactly like success. An approval
path is arbitrary command execution on this machine, so it lives in one place.

UI-side only (imported by ui/, companion/), like status_store. Deliberately
Qt-free so the FastAPI server and the Telegram bot can import it; Qt callers
use ui/permission_relay.py to get the result back on the GUI thread.
"""

import hashlib
import json
import os
from collections import namedtuple
from pathlib import Path
import re
import subprocess
import threading

import status_store

SEND_PERM_SCRIPT = Path(__file__).resolve().parent / "send_permission.ps1"

# The PowerShell helper walks the process table via CIM, which takes 1-2s on a
# loaded machine; anything past this is a hung focus dance, not a slow one.
POWERSHELL_TIMEOUT_SECONDS = 20

STATUS_SENT = "SENT"
STATUS_FOCUS_DENIED = "FOCUS_DENIED"
# Several Claude Code sessions share the terminal window (Windows Terminal
# tabs): the window was focused but nothing typed, since the active tab may
# belong to a different session. The user has to answer in the terminal.
STATUS_AMBIGUOUS = "AMBIGUOUS_WINDOW"
STATUS_NOT_FOUND = "NOT_FOUND"
STATUS_ERROR = "ERROR"

ALLOW = "allow"
DENY = "deny"

# Tokens that mean "yes" for the Antigravity decision file. "always" is an
# approval too, but it is never picked automatically for a generic "allow":
# a remote one-tap approve must not silently widen into a standing grant.
APPROVING_TOKENS = ("y", "yes", "allow", "always")
_GENERIC_ALLOW_PREFERENCE = ("y", "yes", "allow")
_GENERIC_DENY_PREFERENCE = ("n", "no", "deny", "block")
_FALLBACK_CHOICES = ("y", "n")

# Whatever reaches SendKeys must be a plain key sequence. alert_choices comes
# from a JSON file on disk, so it is re-validated here rather than trusted;
# send_permission.ps1 applies the same rule a second time.
_SAFE_TOKEN_RE = re.compile(r"^[a-z0-9]{1,16}$")

FINGERPRINT_CHARS = 16

# Same rule as sanitize_session_id() in both hooks: the ids the hooks write
# never contain anything else, so a record that does was not written by them.
_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
# The Antigravity hook's nonce is secrets.token_hex(16); it becomes part of a
# filename, so anything else is refused outright.
_SAFE_REQUEST_ID_RE = re.compile(r"^[0-9a-f]{16,64}$")

DeliveryResult = namedtuple("DeliveryResult", ["ok", "status", "detail", "token"])


def _result(status, detail="", token=""):
    return DeliveryResult(status == STATUS_SENT, status, detail, token)


def _choices_for(session):
    choices = [str(c).strip().lower() for c in (session.alert_choices or []) if str(c).strip()]
    return choices or list(_FALLBACK_CHOICES)


def resolve_token(session, choice):
    """Maps a choice to the exact token the waiting prompt expects, or None
    when it can't be mapped safely (the caller must then refuse, not guess).

    `choice` is either a raw token taken from session.alert_choices (the popup
    renders one button per token) or a generic "allow"/"deny" from surfaces
    that only offer two buttons. Generic choices map onto the prompt's format:
      - bracket menus [y/n/always]: the first plain yes / no token present;
      - numbered menus (1. Yes / 2. Yes, don't ask again / 3. No): "1" for
        allow, the LAST number for deny - parse_permission_choices keeps only
        the numbers, and Claude Code always lists the refusal option last;
      - nothing parsed: y / n, the same fallback the popup renders.
    """
    normalized = str(choice or "").strip().lower()
    choices = _choices_for(session)

    if normalized in choices:
        token = normalized
    elif normalized in (ALLOW, DENY):
        token = _map_generic(normalized, choices)
    else:
        token = None

    if token is None or not _SAFE_TOKEN_RE.match(token):
        return None
    return token


def _map_generic(decision, choices):
    if all(c.isdigit() for c in choices):
        if len(choices) < 2:
            # A one-option menu has no knowable "no"; and its single option may
            # not be a "yes" either. Refuse rather than guess.
            return None
        return choices[0] if decision == ALLOW else choices[-1]
    preference = _GENERIC_ALLOW_PREFERENCE if decision == ALLOW else _GENERIC_DENY_PREFERENCE
    return next((p for p in preference if p in choices), None)


def prompt_fingerprint(session):
    """Short id binding one specific pending prompt of one session.

    Remote buttons (Telegram) carry this instead of a shell pid or session id,
    so a button tapped late can't answer a *different*, later prompt in the
    same session: Antigravity prompts are keyed by their per-request nonce,
    Claude Code prompts by the record's updatedAt at the time of the alert.
    Fits comfortably inside Telegram's 64-byte callback_data limit.
    """
    binding = session.perm_request_id or repr(float(session.updated_at or 0.0))
    raw = f"{session.session_id}|{binding}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:FINGERPRINT_CHARS]


def find_pending_by_fingerprint(sessions, fingerprint):
    for session in sessions:
        if session.status == "permission" and prompt_fingerprint(session) == fingerprint:
            return session
    return None


def _current_pending(session):
    return find_pending_by_fingerprint(status_store.get_sessions(), prompt_fingerprint(session))


def response_path(session_id, request_id):
    """Where the Antigravity hook waits for the answer to one request, or None
    if the ids could escape STATUS_DIR. The sessionId comes from a JSON file
    anyone with write access to the directory could craft, so it is checked
    against the hooks' own sanitizing rule and the resolved path is confined.
    Keyed by request id too, so concurrent gated calls in one session each
    get their own file instead of consuming each other's answers."""
    if not _SAFE_SESSION_ID_RE.match(str(session_id or "")):
        return None
    if not _SAFE_REQUEST_ID_RE.match(str(request_id or "")):
        return None
    base = status_store.STATUS_DIR.resolve()
    path = (base / f"_perm_response_{session_id}_{request_id}.json").resolve()
    if path.parent != base:
        return None
    return path


def _write_antigravity_response(session, token):
    # Without the nonce the hook (correctly) ignores the file, so writing one
    # anyway would only look like success while the request times out.
    if not session.perm_request_id:
        return _result(STATUS_ERROR, "session has no pending permission request id", token)

    path = response_path(session.session_id, session.perm_request_id)
    if path is None:
        return _result(STATUS_ERROR, "refusing unsafe session or request id", token)

    decision = ALLOW if token in APPROVING_TOKENS else DENY
    payload = json.dumps({"decision": decision, "requestId": session.perm_request_id})
    tmp_path = path.with_name(f"{path.name}.tmp{os.getpid()}.{threading.get_ident()}")
    try:
        status_store.STATUS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(payload, encoding="utf-8")
        # The hook polls this file every 100ms; a plain write_text can be
        # observed half-written and parsed as garbage.
        os.replace(tmp_path, path)
    except OSError as e:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return _result(STATUS_ERROR, f"could not write response file: {e}", token)
    return _result(STATUS_SENT, decision, token)


def _parse_script_output(stdout, token):
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    if last.startswith("SENT"):
        return _result(STATUS_SENT, last, token)
    if last.startswith(STATUS_AMBIGUOUS):
        return _result(
            STATUS_AMBIGUOUS,
            "several sessions share this terminal window - answer in the terminal",
            token,
        )
    if last.startswith(STATUS_FOCUS_DENIED):
        return _result(STATUS_FOCUS_DENIED, "terminal window could not be focused", token)
    if last.startswith(STATUS_NOT_FOUND):
        return _result(STATUS_NOT_FOUND, "terminal window for this session not found", token)
    if last.startswith("ERROR:"):
        return _result(STATUS_ERROR, last[len("ERROR:"):].strip(), token)
    return _result(STATUS_ERROR, "unexpected helper output", token)


def _send_keys_to_terminal(session, token):
    if not session.shell_pid:
        return _result(STATUS_NOT_FOUND, "session has no shell pid", token)
    if not SEND_PERM_SCRIPT.exists():
        return _result(STATUS_ERROR, "send_permission.ps1 is missing", token)
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy", "Bypass",
        "-File", str(SEND_PERM_SCRIPT),
        "-ShellPid", str(int(session.shell_pid)),
        "-Answer", token,
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=POWERSHELL_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return _result(STATUS_ERROR, "timed out focusing the terminal", token)
    except OSError as e:
        return _result(STATUS_ERROR, f"could not start PowerShell: {e}", token)
    return _parse_script_output(completed.stdout, token)


def deliver(session, choice):
    """Synchronously delivers `choice` to `session` and returns a
    DeliveryResult. Blocks for up to POWERSHELL_TIMEOUT_SECONDS on the Claude
    Code path - never call it on the Qt GUI thread or an asyncio loop
    (use deliver_async / asyncio.to_thread). Never raises."""
    try:
        if session is None:
            return _result(STATUS_ERROR, "no session")
        # Callers often hold a snapshot (a popup card built seconds or minutes
        # ago). Re-read the record and require the same prompt to still be
        # pending, so a late click can't answer whatever prompt came next.
        session = _current_pending(session)
        if session is None:
            return _result(STATUS_ERROR, "this permission prompt is no longer pending")
        token = resolve_token(session, choice)
        if token is None:
            return _result(STATUS_ERROR, f"choice {choice!r} does not match this prompt")
        if session.tool == "antigravity":
            return _write_antigravity_response(session, token)
        return _send_keys_to_terminal(session, token)
    except Exception as e:
        return _result(STATUS_ERROR, f"unexpected error: {e}")


def deliver_async(session, choice, callback=None):
    """Runs deliver() on a daemon thread and hands the result to `callback`
    ON THAT WORKER THREAD. Qt code must not touch widgets from there; use
    ui/permission_relay.deliver_in_background, which re-posts to the GUI thread."""

    def _worker():
        result = deliver(session, choice)
        if callback is not None:
            try:
                callback(result)
            except Exception:
                pass

    thread = threading.Thread(target=_worker, daemon=True, name="PermissionDelivery")
    thread.start()
    return thread
