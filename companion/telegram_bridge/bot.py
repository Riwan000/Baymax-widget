"""Telegram Bot daemon for Baymax: The Personal AI Developer Companion.

Supports:
- 1-tap remote permission approval & denial buttons
- Away-from-desk push notifications for completed tasks and errors
- Two-way natural dialogue powered by local Ollama & LangGraph
- Live status checks (/status) and project workspace browser (/projects)
- Strict security filter locked to one Telegram user ID, bound only through
  an explicit local pairing code (see pairing.py) - never "first to /start"
"""

import asyncio
from datetime import datetime
from pathlib import Path
import re
import sys

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import permission_delivery
import status_store
from companion import config as user_config
from companion.brain import memory
from companion.brain.graph import baymax_graph
from companion.health.sensor import health_manager
from companion.telegram_bridge import config, pairing

_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{%d}$" % permission_delivery.FINGERPRINT_CHARS)
UNAUTHORIZED_TEXT = "⛔ Unauthorized. This Baymax companion is private."


def is_authorized(user_id):
    """True only for the paired Telegram user. Never binds anyone: pairing is
    an explicit step (pairing.redeem via `/start <code>`)."""
    allowed = config.load_config().get("allowed_user_id")
    if not allowed or user_id is None:
        return False
    try:
        return int(user_id) == int(allowed)
    except (TypeError, ValueError):
        return False


def _authorized(update):
    """The single gate every handler uses. Also requires a private chat: in a
    group, other members would see approval cards and Baymax's replies."""
    user = update.effective_user
    chat = update.effective_chat
    if user is None or not is_authorized(user.id):
        return False
    return chat is None or chat.type == "private"


async def _try_pairing(update, context):
    """Unauthorized /start: accept `/start <code>` while unpaired, else refuse."""
    user = update.effective_user
    chat = update.effective_chat
    if user is None or update.message is None:
        return False
    if pairing.is_paired() or (chat is not None and chat.type != "private"):
        await update.message.reply_text(UNAUTHORIZED_TEXT)
        return False

    candidate = context.args[0] if getattr(context, "args", None) else ""
    if pairing.redeem(user.id, candidate):
        await update.message.reply_text("🔗 Paired! This chat now controls Baymax.")
        return True

    # Make sure a valid code exists on the PC for the real owner to read; this
    # never reveals it here and never rotates a still-valid one.
    pairing.ensure_code()
    await update.message.reply_text(
        UNAUTHORIZED_TEXT + "\nTo pair, send /start <code> using the code shown on your PC."
    )
    return False


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /start command."""
    if not _authorized(update):
        if not await _try_pairing(update, context):
            return

    profile = memory.get_full_profile()
    name = user_config.get_first_name(profile)
    machine = user_config.get_machine_name(profile)

    msg = (
        f"Hello {name}! I am **Baymax**, your personal developer healthcare and coding companion.\n\n"
        f"📱 **Mobile Link Active:**\n"
        f"I am connected to {machine}. Whenever Claude Code or Antigravity "
        f"requests permission or finishes a task, I will ping you here with 1-tap approval buttons.\n\n"
        f"💡 **Available Commands:**\n"
        f"• `/health` — Developer vitals (focus streak, sleep, breaks)\n"
        f"• `/water` — Log a glass of water\n"
        f"• `/status` — View live coding sessions on your PC\n"
        f"• `/projects` — View your registered workspace projects\n"
        f"• `/stretch` — 60-second ergonomic posture check\n"
        f"• `/fistbump` — Fist bump! 👊\n\n"
        f"You can also chat with me naturally about any code or project anytime!"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /status command: reports live active PC sessions."""
    if not _authorized(update):
        return

    sessions = status_store.get_sessions()
    if not sessions:
        name = user_config.get_first_name(memory.get_full_profile())
        await update.message.reply_text(
            f"💤 **No active sessions right now, {name}.**\n"
            "Your PC is currently idle. I am in recharge mode.",
            parse_mode="Markdown",
        )
        return

    lines = [f"⚡ **Active Sessions ({len(sessions)}):**\n"]
    for s in sessions:
        status_icon = "🚨" if s.status == "permission" else ("🔄" if s.status == "running" else "⚪")
        tool = s.tool.capitalize() if s.tool else "AI"
        dur = f"{s.turn_duration:.1f}s" if s.turn_duration > 0 else "idle"
        tokens = status_store.format_tokens_precise(s.context_tokens)

        lines.append(
            f"{status_icon} *{s.project}* ({tool})\n"
            f"   • Status: `{s.display_status}` | Time: `{dur}`\n"
            f"   • Context: `{tokens}`\n"
            f"   • Task: `{s.task or s.prompt or 'Running'}`\n"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def projects_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /projects command: lists configured project workspaces."""
    if not _authorized(update):
        return

    profile = memory.get_full_profile()
    ws_entries = [(k, v) for k, v in sorted(profile.items()) if k.startswith("workspace_") and v]
    if not ws_entries:
        await update.message.reply_text(
            "📁 **No registered workspaces yet.**\n"
            "Configure `workspaces` in `companion/data/config.json` (or `BAYMAX_WORKSPACES`) and run a scan.",
            parse_mode="Markdown",
        )
        return

    lines = ["📁 **Your Registered Workspaces:**\n"]
    for key, val in ws_entries:
        label = user_config.format_workspace_label(key)
        items = [p for p in val.split(", ") if p]
        lines.append(f"**{label} ({len(items)} items):**")
        for p in items[:12]:
            lines.append(f"• `{p}`")
        if len(items) > 12:
            lines.append(f"• _...and {len(items) - 12} more_")
        lines.append("")

    await update.message.reply_text("\n".join(lines).rstrip(), parse_mode="Markdown")


async def fistbump_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /fistbump."""
    if not _authorized(update):
        return
    await update.message.reply_text(
        "*(Baymax gently waddles forward and extends a soft marshmallow fist)*\n\n"
        "Fist bump? 👊 **Ba-la-la-la-la!**"
    )


async def stretch_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /stretch."""
    if not _authorized(update):
        return
    name = user_config.get_first_name(memory.get_full_profile())
    await update.message.reply_text(
        "*(Baymax blinks slowly and rolls his marshmallow shoulders)*\n\n"
        f"Quick 60-second health check, {name}:\n"
        "1. Roll your shoulders backward 5 times to release cervical spine tension.\n"
        "2. Look at an object 20 feet away for 20 seconds to relax your eye muscles.\n"
        "3. Drink a glass of water."
    )


async def health_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /health: returns live health card."""
    if not _authorized(update):
        return
    card = health_manager.format_summary_card()
    await update.message.reply_text(f"```\n{card}\n```", parse_mode="Markdown")


async def water_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /water: logs 1 glass of water."""
    if not _authorized(update):
        return
    health_manager.ergonomics.log_water(1)
    await update.message.reply_text(
        "*(Baymax records 1 glass of water in your health vitals)*\n\n"
        "Hydration logged! Proper fluid intake keeps cognitive performance optimal. 💧"
    )


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles inline button clicks for permission approvals.

    Buttons carry a prompt fingerprint (permission_delivery.prompt_fingerprint),
    not a pid or session id: the click is resolved against the CURRENT pending
    prompt, so a stale button can't answer a later prompt, and nothing in
    callback_data is trusted beyond selecting which pending prompt is meant."""
    query = update.callback_query
    if query is None:
        return
    if not _authorized(update):
        await query.answer("⛔ Unauthorized.", show_alert=True)
        return
    await query.answer()

    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "perm":
        return
    action, fingerprint = parts[1], parts[2]
    if action not in ("allow", "deny", "explain") or not _FINGERPRINT_RE.match(fingerprint):
        return

    session = permission_delivery.find_pending_by_fingerprint(status_store.get_sessions(), fingerprint)
    original = query.message.text if query.message else ""

    if action == "explain":
        if session is None:
            await query.message.reply_text("This permission request is no longer pending.")
            return
        cmd_text = session.alert_full or session.alert or session.current_tool_detail or "Command details unavailable."
        explanation_state = {
            "user_message": f"Explain what this terminal command does in 2 simple sentences: `{cmd_text}`",
            "task_type": "code",
            "error_context": None,
            "fatigue_score": None,
            "satisfaction_status": "unsatisfied",
            "response": "",
            "deactivated": False,
            "history": [],
        }
        res = await asyncio.to_thread(baymax_graph.invoke, explanation_state)
        await query.message.reply_text(f"🔍 **Baymax Diagnosis:**\n\n{res['response']}")
        return

    time_str = datetime.now().strftime("%H:%M:%S")
    if session is None:
        await query.edit_message_text(f"{original}\n\n⌛ No longer pending ({time_str}) - nothing sent.")
        return

    if not permission_delivery.is_remotely_answerable(session):
        # Can't be answered from here (no hook waiting); deliver() would
        # refuse too - this just says it plainly.
        await query.edit_message_text(f"{original}\n\n⌨️ Answer this one in the terminal on your PC ({time_str}).")
        return

    # deliver() waits up to ~2s for the hook to pick the answer up; keep the
    # bot loop free.
    result = await asyncio.to_thread(permission_delivery.deliver, session, action)
    if result.ok:
        action_label = "✅ Approved" if action == "allow" else "❌ Denied"
        new_text = f"{original}\n\n{action_label} from mobile ({time_str})"
    else:
        new_text = f"{original}\n\n⚠️ Not delivered ({result.status}): {result.detail}"
    await query.edit_message_text(new_text)


async def handle_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Routes incoming text messages through Baymax's LangGraph brain."""
    if not _authorized(update):
        return

    user_text = update.message.text
    if not user_text:
        return

    # Show typing status on Telegram
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    state = {
        "user_message": user_text,
        "task_type": "chat",
        "error_context": None,
        "fatigue_score": None,
        "satisfaction_status": "unsatisfied",
        "response": "",
        "deactivated": False,
        "history": [],
    }

    # Run query through LangGraph
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, baymax_graph.invoke, state)
    reply_text = result.get("response", "I am processing your request.")

    await update.message.reply_text(reply_text)


from telegram.request import HTTPXRequest


def create_telegram_app(token: str):
    """Builds and configures the python-telegram-bot application with resilient network timeouts."""
    request_cfg = HTTPXRequest(
        connection_pool_size=8,
        connect_timeout=30.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=15.0,
    )
    app = ApplicationBuilder().token(token).request(request_cfg).build()

    if not pairing.is_paired():
        # Surface a pairing code in the log / pairing file at startup, so the
        # owner can pair without first poking the bot.
        pairing.ensure_code()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("projects", projects_command))
    app.add_handler(CommandHandler("health", health_command))
    app.add_handler(CommandHandler("vitals", health_command))
    app.add_handler(CommandHandler("water", water_command))
    app.add_handler(CommandHandler("fistbump", fistbump_command))
    app.add_handler(CommandHandler("stretch", stretch_command))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_chat_message))

    return app
