"""The one place that turns a user's approve/deny choice into an answer for a
session waiting on a permission prompt.

Every surface that can approve a tool call (desktop popup,
Mission Control dashboard, Telegram buttons) goes through deliver(). Before
this module existed each surface carried its own copy of the delivery code and
they had drifted apart. An approval path is arbitrary command execution on
this machine, so it lives in one place.

Both tools are answered the same way: the session's hook is blocked on a
permission request with a random request id, and deliver() writes a
per-request response file the hook polls for. Claude Code used to be answered
by focusing its terminal and typing the answer with SendKeys instead; that
was removed because keystrokes go wherever keyboard focus is, and on Windows
that can be a different tab of the same Windows Terminal window or another
window of a multi-window app - nothing the widget can see. A Claude Code
prompt without a request id (old hook install, or the widget wasn't running
when the prompt fired) therefore can't be answered remotely at all: callers
show "answer in the terminal" and can offer focus_terminal(), which only
brings the window forward and never types.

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
import time
import unicodedata

import status_store

FOCUS_SCRIPT = Path(__file__).resolve().parent / "focus_session.ps1"

STATUS_SENT = "SENT"
# No request id: nothing is listening for a response file, so the only place
# this prompt can be answered is the terminal itself.
STATUS_TERMINAL_ONLY = "TERMINAL_ONLY"
# The Claude Code hook stopped waiting (timed out, or was killed) before it
# picked the answer up; the terminal prompt has taken over.
STATUS_EXPIRED = "EXPIRED"
# Part of the request is missing from the text people see. It can be denied,
# never approved.
STATUS_TEXT_CUT = "TEXT_CUT"
STATUS_ERROR = "ERROR"

TERMINAL_ONLY_MESSAGE = "This prompt can only be answered in the terminal."

ALLOW = "allow"
DENY = "deny"
ALWAYS = "always"

# Tokens that mean "yes" for the Antigravity decision file. "always" is an
# approval too, but it is never picked automatically for a generic "allow":
# a remote one-tap approve must not silently widen into a standing grant.
APPROVING_TOKENS = ("y", "yes", "allow", "always")
# Everything else counts as approving, so a word nobody thought of is held back
# rather than let through.
_REFUSING_TOKENS = ("n", "no", "deny", "block", "never", "skip")
_GENERIC_ALLOW_PREFERENCE = ("y", "yes", "allow")
_GENERIC_DENY_PREFERENCE = ("n", "no", "deny", "block")
_FALLBACK_CHOICES = ("y", "n")
# The only decisions hooks/widget_status.py accepts. "always" becomes
# updatedPermissions built by the hook from Claude Code's own suggestions -
# the response file never carries a rule, only this word.
_CLAUDE_DECISIONS = (ALLOW, ALWAYS, DENY)

# alert_choices comes from a JSON file on disk, so it is re-validated here
# rather than trusted before it becomes part of a response. \Z here and below,
# because $ also matches before a final line break.
_SAFE_TOKEN_RE = re.compile(r"^[a-z0-9]{1,16}\Z")

FINGERPRINT_CHARS = 16

# MAX_ALERT_FULL_CHARS in both hooks. The Antigravity hook, and Claude Code
# hooks from before alertCut, cut alertFull there and leave no mark. Repeated
# because the hooks must not import from here.
HOOK_ALERT_LIMIT_CHARS = 2000

_CUT_NOTICE = "Only part of this request is shown, so it can't be approved here. Answer it in the terminal when it asks there."
# Antigravity's hook answers for the user: when nobody does, it says deny, and
# its own prompt never comes. Pointing at a terminal would be a dead end.
_CUT_NOTICE_NO_TERMINAL = (
    "Only part of this request is shown, so it can't be approved. "
    "Antigravity doesn't ask anywhere else: with no answer, it is denied."
)

# Same rule as sanitize_session_id() in both hooks: the ids the hooks write
# never contain anything else, so a record that does was not written by them.
_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,200}\Z")
# Both hooks' nonce is secrets.token_hex(16); it becomes part of a filename,
# so anything else is refused outright.
_SAFE_REQUEST_ID_RE = re.compile(r"^[0-9a-f]{16,64}\Z")

# The Claude Code hook polls every 100ms, so a live hook takes the file within
# a couple of polls. Waiting for that turns "file written" into "hook has it":
# without it, an answer landing just after the hook gave up would be
# reported as approved while the terminal prompt is what's actually waiting.
CLAUDE_ACK_TIMEOUT_SECONDS = 2.0
CLAUDE_ACK_POLL_SECONDS = 0.05

DeliveryResult = namedtuple("DeliveryResult", ["ok", "status", "detail", "token"])


def _result(status, detail="", token=""):
    return DeliveryResult(status == STATUS_SENT, status, detail, token)


def is_remotely_answerable(session):
    """True if some hook is waiting on a response file for this prompt.
    Callers use it to choose between approve/deny buttons and an "answer in
    the terminal" notice."""
    return bool(session is not None and session.status == "permission" and session.perm_request_id)


def is_request_text_cut(session):
    """True if the text shown for this prompt may be only its beginning.

    The rest could be anything ("...long harmless start; rm -rf x"), so
    deliver() refuses to approve it, and no surface should offer to.
    Errs towards True: only an exact False from the hook means "whole", and a
    missing text was not shown at all. A record without the hook's word is
    judged by its text, where a command that really ends in "…", or is exactly
    as long as the limit, counts as cut.
    Not noticed: what the Antigravity hook leaves out without a mark. It
    describes a call ("Writing c.py") instead of listing its input."""
    text = str(session.alert_full or session.alert or "")
    if not text.strip():
        return True
    if session.alert_cut is not None:
        return session.alert_cut is not False
    return len(text) >= HOOK_ALERT_LIMIT_CHARS or text.rstrip().endswith("…")


def asks_in_terminal(session):
    """True if the prompt also comes up in the session's own terminal once
    nobody has answered it here."""
    return session.tool != "antigravity"


def cut_notice(session):
    """Why a cut text can't be approved, and what to do instead."""
    return _CUT_NOTICE if asks_in_terminal(session) else _CUT_NOTICE_NO_TERMINAL


def approves(session, token):
    """True if answering with `token` lets the call run. For Antigravity that
    is exactly what the response file will say."""
    normalized = str(token or "").strip().lower()
    if session.tool == "antigravity":
        return normalized in APPROVING_TOKENS
    return normalized not in _REFUSING_TOKENS


def force_left_to_right(text):
    """The text with every line drawn in the order it is stored and run in.

    Hebrew or Arabic letters alone, without any control character, are enough
    to make a line's parts trade places on screen. The web pages prevent that
    in CSS; Qt and Telegram only understand the override characters. Only
    lines that need them get them, so copying a command stays clean."""
    return "\n".join(
        f"\u202d{line}\u202c" if any(unicodedata.bidirectional(c) in ("R", "AL", "AN") for c in line) else line
        for line in text.split("\n")
    )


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
    same session: prompts are keyed by their per-request nonce, or - for a
    Claude Code prompt without one - by the record's updatedAt at the time of
    the alert.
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
    """Where a hook waits for the answer to one request, or None if the ids
    could escape STATUS_DIR. The sessionId comes from a JSON file anyone with
    write access to the directory could craft, so it is checked against the
    hooks' own sanitizing rule and the resolved path is confined.
    Keyed by request id too, so concurrent prompts in one session each get
    their own file instead of consuming each other's answers."""
    if not _SAFE_SESSION_ID_RE.match(str(session_id or "")):
        return None
    if not _SAFE_REQUEST_ID_RE.match(str(request_id or "")):
        return None
    base = status_store.STATUS_DIR.resolve()
    path = (base / f"_perm_response_{session_id}_{request_id}.json").resolve()
    if path.parent != base:
        return None
    return path


def _write_response_file(path, payload):
    """Atomic write: the hooks poll this file every 100ms, and a plain
    write_text can be observed half-written and parsed as garbage. Returns
    an error string, or None on success."""
    tmp_path = path.with_name(f"{path.name}.tmp{os.getpid()}.{threading.get_ident()}")
    try:
        status_store.STATUS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError as e:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return f"could not write response file: {e}"
    return None


def _write_antigravity_response(session, token):
    # Without the nonce the hook (correctly) ignores the file, so writing one
    # anyway would only look like success while the request times out.
    if not session.perm_request_id:
        return _result(STATUS_ERROR, "session has no pending permission request id", token)

    path = response_path(session.session_id, session.perm_request_id)
    if path is None:
        return _result(STATUS_ERROR, "refusing unsafe session or request id", token)

    decision = ALLOW if approves(session, token) else DENY
    error = _write_response_file(path, {"decision": decision, "requestId": session.perm_request_id})
    if error:
        return _result(STATUS_ERROR, error, token)
    return _result(STATUS_SENT, decision, token)


def _await_claude_ack(path, token):
    """Waits for the hook to take the response file (it renames it away to
    claim it). If it never does, the file is taken back - unlink and the
    hook's rename are both atomic, so exactly one of them wins - and the
    answer is reported as not delivered."""
    deadline = time.monotonic() + CLAUDE_ACK_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not path.exists():
            return _result(STATUS_SENT, token, token)
        time.sleep(CLAUDE_ACK_POLL_SECONDS)
    try:
        path.unlink()
    except FileNotFoundError:
        return _result(STATUS_SENT, token, token)  # claimed at the last moment
    except OSError as e:
        return _result(STATUS_ERROR, f"delivery not confirmed: {e}", token)
    return _result(
        STATUS_EXPIRED,
        "Claude Code stopped waiting for a remote answer - answer in the terminal",
        token,
    )


def _write_claude_response(session, token):
    if not session.perm_request_id:
        return _result(STATUS_TERMINAL_ONLY, TERMINAL_ONLY_MESSAGE, token)
    if token not in _CLAUDE_DECISIONS:
        return _result(STATUS_ERROR, f"choice {token!r} is not a Claude Code decision", token)
    path = response_path(session.session_id, session.perm_request_id)
    if path is None:
        return _result(STATUS_ERROR, "refusing unsafe session or request id", token)
    error = _write_response_file(path, {"decision": token, "requestId": session.perm_request_id})
    if error:
        return _result(STATUS_ERROR, error, token)
    return _await_claude_ack(path, token)


def deliver(session, choice):
    """Synchronously delivers `choice` to `session` and returns a
    DeliveryResult. Blocks for up to CLAUDE_ACK_TIMEOUT_SECONDS on the Claude
    Code path - never call it on the Qt GUI thread or an asyncio loop
    (use deliver_async / asyncio.to_thread). Never raises, never types."""
    try:
        if session is None:
            return _result(STATUS_ERROR, "no session")
        # Callers often hold a snapshot (a popup card built seconds or minutes
        # ago). Re-read the record and require the same prompt to still be
        # pending, so a late click can't answer whatever prompt came next.
        session = _current_pending(session)
        if session is None:
            return _result(STATUS_ERROR, "this permission prompt is no longer pending")
        if session.tool != "antigravity" and not session.perm_request_id:
            return _result(STATUS_TERMINAL_ONLY, TERMINAL_ONLY_MESSAGE)
        token = resolve_token(session, choice)
        if token is None:
            return _result(STATUS_ERROR, f"choice {choice!r} does not match this prompt")
        # Here and not only behind the buttons: a page or a Telegram card from
        # before this rule still has its Approve, and a new surface may forget.
        if approves(session, token) and is_request_text_cut(session):
            return _result(STATUS_TEXT_CUT, cut_notice(session), token)
        if session.tool == "antigravity":
            return _write_antigravity_response(session, token)
        return _write_claude_response(session, token)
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


def focus_terminal(session):
    """Brings the session's terminal window forward so the user can answer
    there - the fallback for prompts with no request id. Only focuses;
    nothing is typed, so landing on the wrong tab or window is harmless.
    Fire-and-forget; returns False if it couldn't even be started."""
    try:
        shell_pid = int(getattr(session, "shell_pid", 0) or 0)
    except (TypeError, ValueError):
        return False
    if shell_pid <= 0 or not FOCUS_SCRIPT.exists():
        return False
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy", "Bypass",
        "-File", str(FOCUS_SCRIPT),
        "-ShellPid", str(shell_pid),
    ]
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )
    except OSError:
        return False
    return True
