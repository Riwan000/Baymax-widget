"""Session event watcher for Telegram push notifications.

Monitors ~/.claude/widget-status/ via status_store and pushes notifications
for permission approvals, completed tasks, and warnings.

Message discipline: a poll cycle must not turn into a burst of one-by-one
pushes. Approval cards are the only events that need their own message (each
carries its own inline keyboard, and Telegram allows one per message), so they
are sent immediately. Every other event found in the same cycle - task
completions, high-context warnings, healthcare alerts - is collected and sent
as ONE digest message, capped at a maximum number of per-session lines. This
is why the per-event "send now" helpers were folded into builders that return
text instead.
"""

import asyncio
import html
import re
import unicodedata

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import permission_delivery
import status_store
from companion.health.sensor import health_manager

# A completion is only worth a push when the turn did real work. The old
# "idle and >5s" rule fired on almost every turn, so ordinary back-and-forth
# produced a steady drip of "Task Finished" pings. Bar the duration far
# higher and require the session to actually report "done".
COMPLETION_MIN_SECONDS = 45.0

# OpenCode has no hook process: every live session in its database is read
# out, whether or not the user is watching it, and rows only carry a title -
# there is no per-turn completion event to report. Its rows are therefore
# ineligible for completion/token alerts; only a *running* OpenCode session
# surfaces in the digest so the user still sees live activity.
NO_COMPLETION_TOOLS = ("opencode",)

# Upper bound on per-session detail lines in a single digest. Beyond this the
# digest would just be the burst we are trying to avoid.
MAX_DIGEST_LINES = 8

# Telegram refuses a message over 4096 characters, counted in UTF-16 units. The
# rest is for the card's own lines and for the result bot.py adds after a tap:
# that edit repeats the whole text, and if refused, the user is never told what
# became of the answer.
MAX_CARD_REQUEST_UNITS = 3000
# What a description keeps when the command needs the room.
MIN_CARD_DESCRIPTION_UNITS = 300
# Only the hook can write this at the start of a line.
_DESCRIPTION_RE = re.compile(r"\n【description(?: · [^】]*)?】")


def _units(text):
    return len(text.encode("utf-16-le", "replace")) // 2


def fit_request_text(text, limit=MAX_CARD_REQUEST_UNITS):
    """(text, cut): the request as it fits on one card. Both ends are kept,
    since what a long command ends with matters as much as how it starts. The
    brackets are the hook's, which a request can't contain."""
    if _units(text) <= limit:
        return text, False
    # Characters may count double, so half as many always fit.
    keep = limit // 2 if any(ord(c) > 0xFFFF for c in text) else limit
    keep -= 60  # the marker line
    head, tail = text[:keep * 2 // 3], text[-(keep // 3):]
    # Half of a ⟨U+202E⟩ would no longer say what it stands for, and an accent
    # whose letter is gone would sit on our "…".
    head = re.sub(r"⟨(?:U(?:\+[0-9A-F]{0,6})?)?\Z", "", head)
    tail = re.sub(r"^(?:(?:U?\+)?[0-9A-F]{1,6})?⟩", "", tail)
    while tail and unicodedata.category(tail[0]) == "Mn":
        tail = tail[1:]
    hidden = len(text) - len(head) - len(tail)
    return f"{head}\n【about {hidden:,} characters not shown】\n…{tail}", True


def _fit_what_runs_first(text, limit):
    """fit_request_text(), but a long description gives way to the rest: it is
    the agent's own account, and must not push out the end of a command."""
    found = _DESCRIPTION_RE.search(text)
    if found is None or _units(text) <= limit:
        return fit_request_text(text, limit)
    runs, description = text[:found.start()], text[found.start():]
    room = max(limit - _units(runs), MIN_CARD_DESCRIPTION_UNITS)
    description, _ = fit_request_text(description, room)
    runs, _ = fit_request_text(runs, limit - _units(description))
    return runs + description, True


def card_request_text(text):
    """The request as the card shows it, with right-to-left letters kept in
    their place. That adds two characters to a line, so it can at most double
    the text."""
    shown, cut = _fit_what_runs_first(text, MAX_CARD_REQUEST_UNITS)
    ordered = permission_delivery.force_left_to_right(shown)
    if _units(ordered) > MAX_CARD_REQUEST_UNITS:
        shown, cut = _fit_what_runs_first(text, MAX_CARD_REQUEST_UNITS // 2)
        ordered = permission_delivery.force_left_to_right(shown)
    return ordered, cut


def request_card(session):
    """(shown, notice): the request as its card shows it, and why it can't be
    approved from there, or "". bot.py asks again when a button is tapped, so
    a card sent before this rule, or by an older version, is held to it too."""
    text = session.alert_full or session.alert or session.current_tool_detail or session.task or "Permission required"
    shown, cut_here = card_request_text(str(text))
    if permission_delivery.is_request_text_cut(session):
        return shown, permission_delivery.cut_notice(session)
    if not cut_here:
        return shown, ""
    # The PC has the rest of this one, so it can still be approved there.
    where = "in the terminal or in Rafiq" if permission_delivery.asks_in_terminal(session) else "in Rafiq"
    return shown, f"Telegram has no room for all of this request, so it can't be approved here. Answer it {where} on your PC."


def request_buttons(session, can_approve):
    """The card's buttons. They name the specific pending prompt, not a pid:
    bot.py resolves the fingerprint against live state and permission_delivery
    maps allow/deny onto whatever tokens this prompt actually accepts."""
    fingerprint = permission_delivery.prompt_fingerprint(session)
    buttons = []
    if permission_delivery.is_remotely_answerable(session):
        approve = [InlineKeyboardButton("✅ Approve", callback_data=f"perm:allow:{fingerprint}")] if can_approve else []
        buttons.append([*approve, InlineKeyboardButton("❌ Deny", callback_data=f"perm:deny:{fingerprint}")])
    buttons.append([InlineKeyboardButton("🔍 Explain Action", callback_data=f"perm:explain:{fingerprint}")])
    return InlineKeyboardMarkup(buttons)


class SessionWatcher:
    def __init__(self, bot, target_chat_id, seen=None):
        """`seen` holds what was already reported, as {kind: set}. The widget
        passes it on when it is replaced by a newer one, which would otherwise
        send every open alert again."""
        seen = {} if seen is None else seen
        self.bot = bot
        self.chat_id = target_chat_id
        self._running = False
        self._seen_permissions = seen.setdefault("permissions", set())
        self._seen_completions = seen.setdefault("completions", set())
        self._last_context_warnings = seen.setdefault("contexts", set())

    async def poll_once(self):
        """Single check of status_store sessions.

        Approval cards go out immediately; everything else accumulates in
        `digest_lines` and is flushed once at the end of the cycle.
        """
        try:
            sessions = status_store.get_sessions()
        except Exception:
            return

        digest_lines = []

        for s in sessions:
            # 1. Permission alerts - always their own message (inline buttons).
            if s.status == "permission":
                # One card per prompt: the Claude Code hook keeps updatedAt
                # unchanged when its remote-answer window closes (same prompt,
                # now terminal-only), so that transition doesn't re-alert.
                perm_key = f"{s.session_id}:{s.updated_at}"
                if perm_key not in self._seen_permissions:
                    self._seen_permissions.add(perm_key)
                    await self._send_permission_alert(s)
                continue

            completes = s.tool not in NO_COMPLETION_TOOLS

            # 2. Task completions - only for sessions that can report a turn
            # (hook sources), only once past the duration bar, and only when
            # the session is genuinely done.
            if completes and self._is_reportable_completion(s):
                done_key = f"{s.session_id}:{s.turn_started_at}"
                if s.turn_started_at > 0 and done_key not in self._seen_completions:
                    self._seen_completions.add(done_key)
                    digest_lines.append(self._completion_line(s))

            # 3. Large context warning (>150k tokens) - keyed off the CURRENT
            # window, not the cumulative total, so an OpenCode session that
            # passed 150k of lifetime traffic doesn't warn every tick.
            if completes and s.context_window > 150_000:
                warn_key = f"{s.session_id}:{s.context_window // 50_000}"
                if warn_key not in self._last_context_warnings:
                    self._last_context_warnings.add(warn_key)
                    digest_lines.append(self._context_line(s))

        # 4. Developer health alerts (late-night, eye strain, posture) - folded
        # into the same digest instead of one message each.
        for alert in health_manager.update():
            digest_lines.append(f"🏥 *Healthcare:* {alert}")

        await self._send_digest(digest_lines)

    def _is_reportable_completion(self, session):
        """True when a session's turn genuinely finished (not a lenient idle).

        An "idle" session is only reported when its last turn was long enough
        to have been real work; "done" is reported once past the same bar.
        """
        if session.turn_duration < COMPLETION_MIN_SECONDS:
            return False
        return session.status in ("done", "idle")

    async def _send_digest(self, lines):
        """Sends the accumulated non-approval events as a single message.

        Collapses what used to be N back-to-back pushes into one edit-free
        message. Empty digests send nothing at all.
        """
        if not lines:
            return

        shown, extra = lines[:MAX_DIGEST_LINES], len(lines) - MAX_DIGEST_LINES
        body = "\n".join(shown)
        if extra > 0:
            body += f"\n_...and {extra} more session update(s)._"

        msg = f"🔔 *Rafiq Live Feed*\n\n{body}"
        try:
            await self.bot.send_message(chat_id=self.chat_id, text=msg, parse_mode="Markdown")
        except Exception:
            pass

    def _completion_line(self, session):
        """One digest line summarising a finished turn."""
        tool_name = session.tool.capitalize() if session.tool else "AI"
        dur_str = f"{session.turn_duration:.1f}s" if session.turn_duration > 0 else "done"
        task_preview = session.task or session.prompt or "Task finished."
        if len(task_preview) > 120:
            task_preview = task_preview[:117] + "…"
        return (
            f"✅ *{session.project}* ({tool_name}) — `{dur_str}`\n"
            f"   📝 {task_preview}"
        )

    def _context_line(self, session):
        """One digest line for a high-context warning."""
        formatted = status_store.format_tokens_precise(session.context_window)
        return (
            f"⚠️ *{session.project}* — context at `{formatted}`\n"
            f"   Consider summarizing or restarting the session."
        )

    async def _send_permission_alert(self, session):
        """Sends an interactive permission request card with 1-tap inline buttons."""
        tool_name = session.tool.capitalize() if session.tool else "Claude"
        shown, notice = request_card(session)
        warning = f"⚠️ <b>{html.escape(notice)}</b>\n\n" if notice else ""

        # No hook is waiting on a response file for this prompt (old hook
        # install, widget down when it fired, or the remote-answer window ran
        # out): Approve/Deny could not work, and typing into the PC's
        # terminal on the user's behalf was removed because it can land in
        # the wrong tab or window. Say so instead of offering dead buttons.
        answerable = permission_delivery.is_remotely_answerable(session)
        if not answerable:
            footer = "⌨️ This one has to be answered in the terminal on your PC."
        elif notice:
            footer = "You can still deny it below:"
        else:
            footer = "Tap an option below to approve from your phone:"
        # HTML, because in Telegram's Markdown a backtick inside a command ends
        # the code span: the rest was formatted as text, or the whole card was
        # refused and the user never heard of the request.
        msg = (
            f"⚡ <b>Rafiq Alert: Approval Required</b>\n\n"
            f"📁 <b>Project:</b> <code>{html.escape(str(session.project))}</code> ({html.escape(tool_name)})\n"
            f"⚙️ <b>Action:</b>\n<pre>{html.escape(shown)}</pre>\n\n"
            f"{warning}{footer}"
        )

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=msg,
                parse_mode="HTML",
                reply_markup=request_buttons(session, can_approve=not notice),
            )
        except Exception:
            pass

    async def run_loop(self, poll_interval=2.0):
        """Continuous polling loop."""
        self._running = True
        while self._running:
            await self.poll_once()
            await asyncio.sleep(poll_interval)

    def stop(self):
        self._running = False
