"""Telegram Bot daemon for Baymax: The Personal AI Developer Companion.

Supports:
- 1-tap remote permission approval & denial buttons
- Away-from-desk push notifications for completed tasks and errors
- Two-way natural dialogue powered by local Ollama & LangGraph
- Live status checks (/status) and project workspace browser (/projects)
- Strict security filter locked to Riwano's Telegram user ID
"""

import asyncio
from datetime import datetime
from pathlib import Path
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

import status_store
from companion.brain import memory
from companion.brain.graph import baymax_graph
from companion.health.sensor import health_manager
from companion.telegram_bridge import config
from companion.telegram_bridge.watcher import SessionWatcher, execute_permission_answer


def is_authorized(user_id: int) -> bool:
    """Verifies that the message sender matches the authorized Telegram user ID."""
    cfg = config.load_config()
    allowed = cfg.get("allowed_user_id")
    if not allowed:
        # First-time bootstrap: auto-bind first user who runs /start
        config.save_config(allowed_user_id=user_id)
        return True
    return user_id == allowed


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /start command."""
    user = update.effective_user
    if not is_authorized(user.id):
        await update.message.reply_text("⛔ Unauthorized. This Baymax companion is private.")
        return

    profile = memory.get_full_profile()
    name = profile.get("name", "Riwano").split()[0]

    msg = (
        f"Hello {name}! I am **Baymax**, your personal developer healthcare and coding companion.\n\n"
        f"📱 **Mobile Link Active:**\n"
        f"I am connected to your Lenovo Legion. Whenever Claude Code or Antigravity "
        f"requests permission or finishes a task, I will ping you here with 1-tap approval buttons.\n\n"
        f"💡 **Available Commands:**\n"
        f"• `/health` — Developer vitals (focus streak, sleep, breaks)\n"
        f"• `/water` — Log a glass of water\n"
        f"• `/status` — View live coding sessions on your PC\n"
        f"• `/projects` — View your 57 registered projects\n"
        f"• `/stretch` — 60-second ergonomic posture check\n"
        f"• `/fistbump` — Fist bump! 👊\n\n"
        f"You can also chat with me naturally about any code or project anytime!"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /status command: reports live active PC sessions."""
    if not is_authorized(update.effective_user.id):
        return

    sessions = status_store.get_sessions()
    if not sessions:
        await update.message.reply_text(
            "💤 **No active sessions right now, Riwano.**\n"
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
    """Handles /projects command: lists Riwano's project workspaces."""
    if not is_authorized(update.effective_user.id):
        return

    profile = memory.get_full_profile()
    lines = ["📁 **Your Registered Workspaces:**\n"]

    if "workspace_main_projects" in profile:
        items = profile["workspace_main_projects"].split(", ")
        lines.append(f"**Main Projects ({len(items)} items):**")
        for p in items[:12]:
            lines.append(f"• `{p}`")
        if len(items) > 12:
            lines.append(f"• _...and {len(items) - 12} more_")
        lines.append("")

    if "workspace_new_things" in profile:
        items = profile["workspace_new_things"].split(", ")
        lines.append(f"**New Things ({len(items)} items):**")
        for p in items:
            lines.append(f"• `{p}`")
        lines.append("")

    if "workspace_research_papers" in profile:
        items = profile["workspace_research_papers"].split(", ")
        lines.append(f"**Research Papers ({len(items)} items):**")
        for p in items:
            lines.append(f"• `{p}`")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def fistbump_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /fistbump."""
    if not is_authorized(update.effective_user.id):
        return
    await update.message.reply_text(
        "*(Baymax gently waddles forward and extends a soft marshmallow fist)*\n\n"
        "Fist bump? 👊 **Ba-la-la-la-la!**"
    )


async def stretch_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /stretch."""
    if not is_authorized(update.effective_user.id):
        return
    await update.message.reply_text(
        "*(Baymax blinks slowly and rolls his marshmallow shoulders)*\n\n"
        "Quick 60-second health check, Riwano:\n"
        "1. Roll your shoulders backward 5 times to release cervical spine tension.\n"
        "2. Look at an object 20 feet away for 20 seconds to relax your eye muscles.\n"
        "3. Drink a glass of water."
    )


async def health_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /health: returns live health card."""
    if not is_authorized(update.effective_user.id):
        return
    card = health_manager.format_summary_card()
    await update.message.reply_text(f"```\n{card}\n```", parse_mode="Markdown")


async def water_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /water: logs 1 glass of water."""
    if not is_authorized(update.effective_user.id):
        return
    health_manager.ergonomics.log_water(1)
    await update.message.reply_text(
        "*(Baymax records 1 glass of water in your health vitals)*\n\n"
        "Hydration logged! Proper fluid intake keeps cognitive performance optimal. 💧"
    )


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles inline button clicks for permission approvals."""
    query = update.callback_query
    await query.answer()

    if not is_authorized(query.from_user.id):
        await query.edit_message_text("⛔ Unauthorized action.")
        return

    data = query.data or ""
    parts = data.split(":")

    if len(parts) >= 3 and parts[0] == "perm":
        action = parts[1]  # 'y', 'n', 'explain'
        target = parts[2]  # shell_pid or session_id

        if action in ["y", "n"]:
            shell_pid = int(target)
            success = execute_permission_answer(shell_pid, action)
            action_label = "✅ Approved" if action == "y" else "❌ Denied"
            time_str = datetime.now().strftime("%H:%M:%S")

            if success:
                new_text = f"{query.message.text}\n\n**{action_label} by Riwano on mobile ({time_str})**"
            else:
                new_text = f"{query.message.text}\n\n⚠️ Failed to deliver command to process PID {shell_pid}."

            await query.edit_message_text(new_text, parse_mode="Markdown")

        elif action == "explain":
            session_id = target
            # Find session details
            sessions = status_store.get_sessions()
            matched = next((s for s in sessions if s.session_id == session_id), None)
            cmd_text = matched.alert_full or matched.alert or matched.current_tool_detail if matched else "Command details unavailable."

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
            res = baymax_graph.invoke(explanation_state)
            await query.message.reply_text(f"🔍 **Baymax Diagnosis:**\n\n{res['response']}")


async def handle_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Routes incoming text messages through Baymax's LangGraph brain."""
    if not is_authorized(update.effective_user.id):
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
    reply_text = result.get("response", "I am processing your request, Riwano.")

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
