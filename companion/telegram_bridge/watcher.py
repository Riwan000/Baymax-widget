"""Session event watcher for Telegram push notifications.

Monitors ~/.claude/widget-status/ via status_store and pushes notifications
for permission approvals, completed tasks, and warnings.
"""

import asyncio

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import permission_delivery
import status_store
from companion.health.sensor import health_manager


class SessionWatcher:
    def __init__(self, bot, target_chat_id):
        self.bot = bot
        self.chat_id = target_chat_id
        self._running = False
        self._seen_permissions = set()
        self._seen_completions = set()
        self._last_context_warnings = set()

    async def poll_once(self):
        """Single check of status_store sessions."""
        try:
            sessions = status_store.get_sessions()
        except Exception:
            return

        for s in sessions:
            # 1. Permission alerts
            if s.status == "permission":
                # One card per prompt: the Claude Code hook keeps updatedAt
                # unchanged when its remote-answer window closes (same prompt,
                # now terminal-only), so that transition doesn't re-alert.
                perm_key = f"{s.session_id}:{s.updated_at}"
                if perm_key not in self._seen_permissions:
                    self._seen_permissions.add(perm_key)
                    await self._send_permission_alert(s)

            # 2. Task completions
            elif s.status == "done" or (s.turn_duration > 5.0 and s.status == "idle"):
                done_key = f"{s.session_id}:{s.turn_started_at}"
                if s.turn_started_at > 0 and done_key not in self._seen_completions:
                    self._seen_completions.add(done_key)
                    await self._send_task_completed(s)

            # 3. Large context warning (>150k tokens)
            if s.context_tokens > 150_000:
                warn_key = f"{s.session_id}:{s.context_tokens // 50_000}"
                if warn_key not in self._last_context_warnings:
                    self._last_context_warnings.add(warn_key)
                    await self._send_token_warning(s)

        # 4. Developer health alerts (late-night, eye strain, posture)
        health_alerts = health_manager.update()
        for alert in health_alerts:
            try:
                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=f"🏥 *Baymax Healthcare Sensor:*\n\n{alert}",
                    parse_mode="Markdown",
                )
            except Exception:
                pass

    async def _send_permission_alert(self, session):
        """Sends an interactive permission request card with 1-tap inline buttons."""
        tool_name = session.tool.capitalize() if session.tool else "Claude"
        alert_text = session.alert_full or session.alert or session.current_tool_detail or session.task or "Permission required"

        # Truncate if unusually long for Telegram
        if len(alert_text) > 800:
            alert_text = alert_text[:797] + "…"

        # No hook is waiting on a response file for this prompt (old hook
        # install, widget down when it fired, or the remote-answer window ran
        # out): Approve/Deny could not work, and typing into the PC's
        # terminal on the user's behalf was removed because it can land in
        # the wrong tab or window. Say so instead of offering dead buttons.
        answerable = permission_delivery.is_remotely_answerable(session)
        footer = (
            "Tap an option below to approve from your phone:"
            if answerable
            else "⌨️ This one has to be answered in the terminal on your PC."
        )
        msg = (
            f"⚡ *Baymax Alert: Approval Required*\n\n"
            f"📁 *Project:* `{session.project}` ({tool_name})\n"
            f"⚙️ *Action:*\n`{alert_text}`\n\n"
            f"{footer}"
        )

        # Buttons name the specific pending prompt, not a pid: bot.py resolves
        # the fingerprint against live state and permission_delivery maps
        # allow/deny onto whatever tokens this prompt actually accepts.
        fingerprint = permission_delivery.prompt_fingerprint(session)
        buttons = []
        if answerable:
            buttons.append([
                InlineKeyboardButton("✅ Approve", callback_data=f"perm:allow:{fingerprint}"),
                InlineKeyboardButton("❌ Deny", callback_data=f"perm:deny:{fingerprint}"),
            ])
        buttons.append([
            InlineKeyboardButton("🔍 Explain Action", callback_data=f"perm:explain:{fingerprint}"),
        ])
        keyboard = InlineKeyboardMarkup(buttons)

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=msg,
                parse_mode="Markdown",
                reply_markup=keyboard,
            )
        except Exception:
            pass

    async def _send_task_completed(self, session):
        """Pushes a completion notification with duration and stats."""
        tool_name = session.tool.capitalize() if session.tool else "AI"
        dur_str = f"{session.turn_duration:.1f}s" if session.turn_duration > 0 else "done"
        task_preview = session.task or session.prompt or "Task finished successfully."
        if len(task_preview) > 200:
            task_preview = task_preview[:197] + "…"

        msg = (
            f"✅ *Task Finished — {session.project}*\n"
            f"⏱️ Duration: `{dur_str}` | Source: `{tool_name}`\n\n"
            f"📝 *Summary:*\n{task_preview}"
        )

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=msg,
                parse_mode="Markdown",
            )
        except Exception:
            pass

    async def _send_token_warning(self, session):
        """Warns user about high token count."""
        formatted = status_store.format_tokens_precise(session.context_tokens)
        msg = (
            f"⚠️ *High Context Warning — {session.project}*\n"
            f"Context size has reached `{formatted}`.\n"
            f"Consider summarizing or restarting the session to optimize latency and cost."
        )
        try:
            await self.bot.send_message(chat_id=self.chat_id, text=msg, parse_mode="Markdown")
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
