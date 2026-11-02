"""Explicit one-time pairing between this PC and one Telegram account.

The bot used to bind whichever account sent /start first when no
allowed_user_id was configured. Bot usernames are public and searchable, so
anyone who found the bot before its owner got 1-tap approval of tool calls,
i.e. remote command execution on this machine.

Now pairing requires proof of access to this PC: a short code that exists only
locally (PAIRING_FILE only - never the log, which tends to get pasted into
bug reports), which the owner sends as `/start <code>`. The
code is random (secrets), expires, works once, and each Telegram account gets
only a handful of wrong guesses. Until paired, every handler refuses.
"""

import hmac
import logging
import secrets
import threading
import time

from companion.telegram_bridge import config

PAIRING_TTL_SECONDS = 10 * 60
MAX_FAILURES_PER_USER = 5
CODE_LENGTH = 10
# No 0/O/1/I/L: the code is read off a monitor and typed on a phone.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PAIRING_FILE = config.CONFIG_FILE.parent / "telegram_pairing_code.txt"

logger = logging.getLogger("baymax.telegram")

_lock = threading.Lock()
_state = {"code": "", "expires_at": 0.0}
_failures = {}


def is_paired():
    return bool(config.load_config().get("allowed_user_id"))


def _write_code_file(code, expires_at):
    try:
        PAIRING_FILE.parent.mkdir(parents=True, exist_ok=True)
        expiry = time.strftime("%H:%M:%S", time.localtime(expires_at))
        PAIRING_FILE.write_text(
            f"Send this to your Baymax bot on Telegram:\n\n/start {code}\n\n"
            f"Single use, expires at {expiry}.\n",
            encoding="utf-8",
        )
    except OSError:
        logger.exception("Could not write Telegram pairing code file")


def _remove_code_file():
    try:
        PAIRING_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def issue_code(now=None):
    """Creates a fresh code (invalidating any previous one), writes it to
    PAIRING_FILE, and returns it. The log only says where the file is."""
    now = time.time() if now is None else now
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    expires_at = now + PAIRING_TTL_SECONDS
    with _lock:
        _state["code"] = code
        _state["expires_at"] = expires_at
    _write_code_file(code, expires_at)
    logger.warning(
        "Telegram bot is not paired. Pairing code (single use, valid %d min) "
        "written to %s",
        PAIRING_TTL_SECONDS // 60, PAIRING_FILE,
    )
    return code


def ensure_code(now=None):
    """Returns the current unexpired code, issuing a new one only if there is
    none - so a stranger spamming /start can't keep rotating the code out from
    under the owner. Returns None once paired."""
    if is_paired():
        return None
    now = time.time() if now is None else now
    with _lock:
        if _state["code"] and now < _state["expires_at"]:
            return _state["code"]
    return issue_code(now)


def redeem(user_id, candidate, now=None):
    """Pairs `user_id` if `candidate` is the current code. Single use: the
    code is consumed under the lock before the binding is saved, so two
    concurrent redeems can't both succeed."""
    if is_paired():
        return False
    now = time.time() if now is None else now
    candidate = str(candidate or "").strip().upper()
    if not candidate:
        return False

    with _lock:
        if _failures.get(user_id, 0) >= MAX_FAILURES_PER_USER:
            return False
        code = _state["code"]
        matched = (
            bool(code)
            and now < _state["expires_at"]
            and hmac.compare_digest(candidate.encode("utf-8"), code.encode("utf-8"))
        )
        if not matched:
            _failures[user_id] = _failures.get(user_id, 0) + 1
            return False
        _state["code"] = ""
        _state["expires_at"] = 0.0

    config.save_config(allowed_user_id=user_id)
    _remove_code_file()
    logger.warning("Telegram bot paired to user id %s", user_id)
    return True


def _reset_for_tests():
    with _lock:
        _state["code"] = ""
        _state["expires_at"] = 0.0
        _failures.clear()
