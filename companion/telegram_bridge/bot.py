"""Telegram Bot daemon for Rafiq: The Personal AI Developer Companion.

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
import io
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
from companion.brain import excalidraw_render, knowledge, memory
class _LazyRafiqGraph:
    """Defers importing langgraph until the Telegram bot actually handles a message."""

    def invoke(self, *args, **kwargs):
        from companion.brain.graph import rafiq_graph
        return rafiq_graph.invoke(*args, **kwargs)


rafiq_graph = _LazyRafiqGraph()
from companion.health.sensor import health_manager
from companion.system_monitor import get_system_monitor
from companion.telegram_bridge import config, pairing
from companion.telegram_bridge.watcher import fit_request_text, request_buttons, request_card

_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{%d}\Z" % permission_delivery.FINGERPRINT_CHARS)
MAX_EXPLAINED_CHARS = 2000
UNAUTHORIZED_TEXT = "⛔ Unauthorized. This Rafiq companion is private."

# Per-chat sliding conversation history so follow-ups like "Yes" or
# "Send the diagram" retain context across Telegram messages.
_CHAT_HISTORIES = {}
_MAX_HISTORY_MESSAGES = 10


def _append_history(chat_id, role, content):
    hist = _CHAT_HISTORIES.setdefault(chat_id, [])
    hist.append({"role": role, "content": str(content)})
    if len(hist) > _MAX_HISTORY_MESSAGES:
        del hist[:-_MAX_HISTORY_MESSAGES]


def _resolve_screenshot_query(user_text, history):
    """Returns a query string if the user is requesting an Excalidraw screenshot
    (directly or as a follow-up like 'Yes' / 'Send the diagram'), else None."""
    if excalidraw_render.is_screenshot_request(user_text):
        # If the user just wrote "Send the diagram" with no topic/page, pull
        # the topic from the most recent conversation turn.
        topic_only = excalidraw_render._extract_topic_keywords(user_text)
        if not topic_only and history:
            recent = " ".join(m["content"] for m in history[-2:])
            return f"{user_text} {recent}"
        return user_text

    if excalidraw_render.is_affirmative_followup(user_text) and history:
        recent = " ".join(m["content"] for m in history[-2:])
        if excalidraw_render.is_screenshot_request(recent) or any(
            w in recent.lower() for w in ("excalidraw", "diagram", "screenshot", "canvas")
        ):
            return recent

    return None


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
    group, other members would see approval cards and Rafiq's replies."""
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
        await update.message.reply_text("🔗 Paired! This chat now controls Rafiq.")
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
        f"Hello {name}! I am **Rafiq**, your personal developer companion.\n\n"
        f"📱 **Mobile Link Active:**\n"
        f"I am connected to {machine}. Whenever Claude Code or Antigravity "
        f"requests permission or finishes a task, I will ping you here with 1-tap approval buttons.\n\n"
        f"💡 **Available Commands:**\n"
        f"• `/health` — Developer vitals (focus streak, sleep, breaks)\n"
        f"• `/system` (`/gpu`, `/ram`) — Live CPU, RAM, dGPU + iGPU & Top Processes\n"
        f"• `/power` (`/electricity`, `/battery`) — Live Watts, Wh/kWh, Battery Health & Cost\n"
        f"• `/wifi` (`/speedtest`) — Connected Wi-Fi link speed & live internet speed test\n"
        f"• `/logs` — 30-day rolling DB logs of Wi-Fi speed, electricity & hardware\n"
        f"• `/water` — Log a glass of water\n"
        f"• `/todo [text]` — View or add to your to-do list\n"
        f"• `/status` — View live coding sessions on your PC\n"
        f"• `/projects` — View your registered workspace projects\n"
        f"• `/notes` — View Excalidraw pages, Markdown & Brain notes\n"
        f"• `/note <text>` — Save a note to Rafiq's Brain & Markdown\n"
        f"• `/excalidraw [page]` — Read notes from an Excalidraw page\n"
        f"• `/ss <page or topic>` — Send a PNG screenshot of an Excalidraw diagram\n"
        f"• `/stretch` — 60-second ergonomic posture check\n"
        f"• `/fistbump` — Fist bump! 👊\n\n"
        f"You can also chat with me naturally about any code, note, or project anytime!"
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
            "Configure `workspaces` in `companion/data/config.json` (or `RAFIQ_WORKSPACES`) and run a scan.",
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
        "Rafiq is ready when you are.\n\n"
        "Fist bump? 👊 **Ba-la-la-la-la!**"
    )


async def stretch_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /stretch."""
    if not _authorized(update):
        return
    name = user_config.get_first_name(memory.get_full_profile())
    await update.message.reply_text(
        "Take your time - I am not going anywhere.\n\n"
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


async def system_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /system, /pc, /gpu, /ram: returns live CPU, RAM, dGPU + iGPU, Disk & Top Processes."""
    if not _authorized(update):
        return
    card = await asyncio.to_thread(get_system_monitor().format_system_card)
    await update.message.reply_text(f"```\n{card}\n```", parse_mode="Markdown")


async def power_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /power, /electricity, /battery, /energy: returns live Wattage, Wh/kWh, Battery Health & Cost."""
    if not _authorized(update):
        return
    card = await asyncio.to_thread(get_system_monitor().format_electricity_card)
    await update.message.reply_text(f"```\n{card}\n```", parse_mode="Markdown")


async def logs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /logs: returns 30-day rolling DB summary of Wi-Fi speed, electricity & system logs."""
    if not _authorized(update):
        return
    card = await asyncio.to_thread(get_system_monitor().format_logs_card)
    await update.message.reply_text(f"```\n{card}\n```", parse_mode="Markdown")


async def wifi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /wifi and /speedtest: reports Wi-Fi PHY link speed and runs live bandwidth test."""
    if not _authorized(update):
        return
    raw_text = (update.message.text or "").lower()
    args = [a.lower() for a in (getattr(context, "args", None) or [])]
    run_bw = raw_text.startswith("/speedtest") or "test" in args or "speed" in args
    if run_bw:
        await update.message.reply_text("📶 Running live multi-stream Wi-Fi speed test on your PC (~6s)...")
    card = await asyncio.to_thread(get_system_monitor().format_wifi_card, run_bw)
    await update.message.reply_text(f"```\n{card}\n```", parse_mode="Markdown")


async def water_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /water: logs 1 glass of water."""
    if not _authorized(update):
        return
    health_manager.ergonomics.log_water(1)
    await update.message.reply_text(
        "*(Rafiq records 1 glass of water in your health vitals)*\n\n"
        "Hydration logged! Proper fluid intake keeps cognitive performance optimal. 💧"
    )


async def todo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /todo.

    With no argument it lists the open items; with text it adds one. The list
    is opt-in via config, but a bare /todo still works as a quick capture target
    even before the widget panel has been opened, because the store is shared."""
    if not _authorized(update):
        return
    from companion.todo import get_todo_manager

    text = " ".join(context.args) if context.args else ""
    manager = get_todo_manager()
    if text.strip():
        manager.add(text.strip())
        await update.message.reply_text(
            "\U0001F4DD Added to your list: *" + text.strip() + "*\n\n"
            "It will show up in the widget's To-Do panel and in `todo.md`."
        )
        return

    items = manager.list_todos()
    if not items:
        await update.message.reply_text(
            "\u2705 **To-Do List is empty.**\nSend `/todo <text>` to add a task."
        )
        return
    lines = ["\u2705 **Open Tasks:**\n"]
    for item in items:
        mark = "\u2605 " if item["is_must_win"] else "\u2022 "
        tail = " _(carried " + str(item["carry_count"]) + "x)_" if item["carry_count"] else ""
        proj = " \u2014 `" + item["project"] + "`" if item["project"] else ""
        lines.append(mark + item["title"] + proj + tail)
    lines.append("\nSend `/todo <text>` to add another.")
    await update.message.reply_text("\n".join(lines))


async def notes_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /notes: lists connected Excalidraw pages, SQLite notes, Markdown files, and Notion status."""
    if not _authorized(update):
        return
    ex = knowledge.list_excalidraw_notebooks()
    dev_notes = memory.get_developer_notes(limit=10)
    md_files = knowledge.list_markdown_notes(max_files=10)
    notion_ok = knowledge.is_notion_configured()

    lines = ["📚 **Rafiq Connected Knowledge & Notes:**\n"]
    if ex.get("available"):
        pages = ex.get("pages") or []
        lines.append(f"🎨 **Excalidraw Notebooks ({len(pages)} pages):**")
        for pg in pages[:12]:
            folder = f" [{pg['folder_name']}]" if pg.get("folder_name") else ""
            active = " *(active)*" if pg.get("is_active") else ""
            lines.append(f"• `{pg['name']}`{folder} — {pg['note_count']} notes{active}")
    else:
        lines.append("🎨 **Excalidraw:** Not detected")

    lines.append(f"\n🧠 **Rafiq Brain Notes ({len(dev_notes)}):**")
    if not dev_notes:
        lines.append("• _None yet. Send `/note <title> | <content>` to save one._")
    else:
        for dn in dev_notes[:6]:
            lines.append(f"• *{dn['title']}*: {str(dn['content'])[:80]}")

    lines.append(f"\n📄 **Markdown (.md) Files:** {len(md_files)} indexed")
    lines.append(f"📓 **Notion:** {'Connected' if notion_ok else 'Not configured'}")
    await update.message.reply_text("\n".join(lines))


async def note_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /note <title> | <content>: saves a note to Rafiq's Brain & local Markdown."""
    if not _authorized(update):
        return
    raw_args = " ".join(getattr(context, "args", None) or []).strip()
    if not raw_args:
        await update.message.reply_text("Usage: `/note <title> | <content>` or `/note <your note text>`", parse_mode="Markdown")
        return

    if "|" in raw_args:
        title, body = [p.strip() for p in raw_args.split("|", 1)]
    elif ":" in raw_args and len(raw_args.split(":", 1)[0]) < 45:
        title, body = [p.strip() for p in raw_args.split(":", 1)]
    else:
        title = " ".join(raw_args.split()[:5]) or "Telegram Note"
        body = raw_args

    note_id = memory.save_developer_note(title=title, content=body, source="telegram")
    knowledge.save_markdown_note(title=title, content=body)
    await update.message.reply_text(f"📝 Saved Note #{note_id} (**{title}**) to Rafiq Brain and Markdown! Ask me any doubts about it anytime.")


async def excalidraw_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /excalidraw [page]: reads notes from an Excalidraw canvas page."""
    if not _authorized(update):
        return
    page_q = " ".join(getattr(context, "args", None) or []).strip() or "active"
    pg = knowledge.read_excalidraw_page(page_q)
    if not pg:
        await update.message.reply_text(f"Could not find Excalidraw page matching '{page_q}'. Use `/notes` to list all pages.")
        return

    notes = pg.get("notes") or []
    lines = [f"🎨 **Excalidraw Page: {pg['name']} ({len(notes)} notes)**\n"]
    for idx, n in enumerate(notes[:15], 1):
        snippet = n["text"].replace("\n", " ")[:180]
        lines.append(f"{idx}. {snippet}")
    if len(notes) > 15:
        lines.append(f"\n_...and {len(notes) - 15} more notes on this canvas._")
    await update.message.reply_text("\n".join(lines))


async def idea_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /idea <title> [| YYYY-MM-DD [| reason]] to capture into Personal OS."""
    if not _authorized(update):
        return
    from companion import personal_os

    raw = " ".join(getattr(context, "args", None) or []).strip()
    if not raw:
        await update.message.reply_text(
            "Usage: `/idea <title>` or `/idea <title> | <YYYY-MM-DD> | <reason>`",
            parse_mode="Markdown",
        )
        return
    parts = [p.strip() for p in raw.split("|")]
    title = parts[0]
    parked_until = parts[1] if len(parts) > 1 else ""
    park_reason = parts[2] if len(parts) > 2 else ""
    try:
        idea = personal_os.capture_idea(
            title,
            parked_until=parked_until,
            park_reason=park_reason,
        )
        personal_os.export_mirrors()
    except ValueError as exc:
        await update.message.reply_text(f"⚠️ {exc}")
        return
    tail = f" (revisit {idea['parked_until']})" if idea.get("parked_until") else ""
    await update.message.reply_text(f"💡 Captured #{idea['id']}: {idea['title']}{tail}")


async def park_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /park <slug> [YYYY-MM-DD] [reason...] to park a project."""
    if not _authorized(update):
        return
    from companion import personal_os

    args = list(getattr(context, "args", None) or [])
    if not args:
        await update.message.reply_text(
            "Usage: `/park <project-slug> [YYYY-MM-DD] [reason]`",
            parse_mode="Markdown",
        )
        return
    slug = args[0]
    parked_until = ""
    reason_parts = args[1:]
    if len(args) > 1 and re.match(r"^\d{4}-\d{2}-\d{2}$", args[1]):
        parked_until = args[1]
        reason_parts = args[2:]
    try:
        proj = personal_os.park_project(
            slug,
            parked_until=parked_until,
            park_reason=" ".join(reason_parts),
        )
        personal_os.export_mirrors()
    except (KeyError, ValueError) as exc:
        await update.message.reply_text(f"⚠️ {exc}")
        return
    until_txt = proj["parked_until"] or "unscheduled"
    await update.message.reply_text(f"🅿️ Parked {proj['name']} until {until_txt}.")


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
        # The model may be a hosted one: a whole file's new content is more than
        # it needs to say what the action does.
        cmd_text, _ = fit_request_text(str(cmd_text), MAX_EXPLAINED_CHARS)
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
        typing_task = (
            asyncio.create_task(_keep_typing(context.bot, update.effective_chat.id))
            if update.effective_chat is not None
            else None
        )
        try:
            res = await asyncio.to_thread(rafiq_graph.invoke, explanation_state)
        finally:
            if typing_task is not None:
                typing_task.cancel()
                try:
                    await typing_task
                except asyncio.CancelledError:
                    pass
        await query.message.reply_text(f"🔍 **Rafiq Diagnosis:**\n\n{res['response']}")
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

    # deliver() knows what the hook cut, but not what this card had no room for.
    notice = request_card(session)[1] if action == "allow" else ""
    if notice:
        # Editing a message drops its buttons, and Deny has to stay.
        await query.edit_message_text(
            f"{original}\n\n⚠️ Not approved ({time_str}). {notice}",
            reply_markup=request_buttons(session, can_approve=False),
        )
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


async def _keep_typing(bot, chat_id, interval=4.0):
    """Telegram clears the 'typing...' indicator after ~5s; refresh it until cancelled."""
    try:
        while True:
            try:
                await bot.send_chat_action(chat_id=chat_id, action="typing")
            except Exception:
                pass
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        return


async def _send_excalidraw_photo(update: Update, context: ContextTypes.DEFAULT_TYPE, res):
    """Sends a rendered Excalidraw PNG screenshot to Telegram with a clean caption."""
    page_name = res.get("page_name") or "Excalidraw"
    title = res.get("title") or page_name
    caption = (
        f"🎨 Excalidraw: {page_name} — {title}"
        if title.lower() != page_name.lower()
        else f"🎨 Excalidraw: {page_name}"
    )
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{page_name}_{title}".lower()).strip("_") or "excalidraw"
    bio = io.BytesIO(res["png_bytes"])
    bio.name = f"{slug}.png"
    await update.message.reply_photo(photo=bio, filename=bio.name, caption=caption)
    return caption


async def ss_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles /ss <page or topic> and /diagram <page or topic>: sends an Excalidraw screenshot."""
    if not _authorized(update):
        return
    query = " ".join(getattr(context, "args", None) or []).strip()
    if not query:
        await update.message.reply_text(
            "Usage: `/ss <page or topic>` (e.g. `/ss SWE transformer` or `/ss Trading`)",
            parse_mode="Markdown",
        )
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="upload_photo")
    res = await asyncio.to_thread(excalidraw_render.render_excalidraw_screenshot, query)
    if not res.get("ok"):
        await update.message.reply_text(f"Could not render Excalidraw diagram: {res.get('error')}")
        return
    caption = await _send_excalidraw_photo(update, context, res)
    _append_history(update.effective_chat.id, "user", f"/ss {query}")
    _append_history(update.effective_chat.id, "assistant", f"[Sent screenshot: {caption}]")


async def handle_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Routes incoming text messages through Rafiq's LangGraph brain (and sends
    Excalidraw diagram screenshots directly when requested)."""
    if not _authorized(update):
        return

    user_text = update.message.text
    if not user_text:
        return

    chat_id = update.effective_chat.id
    history = list(_CHAT_HISTORIES.get(chat_id, []))

    # Include Telegram quoted-reply text so replying "Send the diagram" to an
    # earlier message works even after a daemon restart.
    replied = getattr(update.message, "reply_to_message", None)
    replied_text = getattr(replied, "text", None) if replied is not None else None
    effective_history = list(history)
    if replied_text and isinstance(replied_text, str):
        effective_history.append({"role": "assistant", "content": replied_text})

    # Fast path: render and send Excalidraw diagram screenshots directly (~300ms)
    ss_query = _resolve_screenshot_query(user_text, effective_history)
    if ss_query:
        await context.bot.send_chat_action(chat_id=chat_id, action="upload_photo")
        res = await asyncio.to_thread(excalidraw_render.render_excalidraw_screenshot, ss_query)
        if res.get("ok"):
            caption = await _send_excalidraw_photo(update, context, res)
            _append_history(chat_id, "user", user_text)
            _append_history(chat_id, "assistant", f"[Sent screenshot: {caption}]")
            return

    # Send one typing action immediately, then refresh every 4s if inference takes >5s.
    typing_task = asyncio.create_task(_keep_typing(context.bot, chat_id))
    # Lets the task start: a reply that is ready at once cancelled it before that.
    await asyncio.sleep(0)

    state = {
        "user_message": user_text,
        "task_type": "chat",
        "error_context": None,
        "fatigue_score": None,
        "satisfaction_status": "unsatisfied",
        "response": "",
        "deactivated": False,
        "history": effective_history,
    }

    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, rafiq_graph.invoke, state)
    finally:
        typing_task.cancel()
        try:
            await typing_task
        except asyncio.CancelledError:
            pass

    reply_text = result.get("response", "I am processing your request.")

    await update.message.reply_text(reply_text)
    _append_history(chat_id, "user", user_text)
    _append_history(chat_id, "assistant", reply_text)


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
    # concurrent_updates(True) prevents a slow LLM reply from blocking fast
    # commands (/status, /health) or 1-tap permission approvals behind it.
    app = (
        ApplicationBuilder()
        .token(token)
        .request(request_cfg)
        .concurrent_updates(True)
        .build()
    )

    if not pairing.is_paired():
        # Surface a pairing code in the log / pairing file at startup, so the
        # owner can pair without first poking the bot.
        pairing.ensure_code()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("projects", projects_command))
    app.add_handler(CommandHandler("health", health_command))
    app.add_handler(CommandHandler("vitals", health_command))
    app.add_handler(CommandHandler("system", system_command))
    app.add_handler(CommandHandler("pc", system_command))
    app.add_handler(CommandHandler("gpu", system_command))
    app.add_handler(CommandHandler("ram", system_command))
    app.add_handler(CommandHandler("power", power_command))
    app.add_handler(CommandHandler("electricity", power_command))
    app.add_handler(CommandHandler("battery", power_command))
    app.add_handler(CommandHandler("energy", power_command))
    app.add_handler(CommandHandler("wifi", wifi_command))
    app.add_handler(CommandHandler("speedtest", wifi_command))
    app.add_handler(CommandHandler("logs", logs_command))
    app.add_handler(CommandHandler("water", water_command))
    app.add_handler(CommandHandler("todo", todo_command))
    app.add_handler(CommandHandler("idea", idea_command))
    app.add_handler(CommandHandler("park", park_command))
    app.add_handler(CommandHandler("notes", notes_command))
    app.add_handler(CommandHandler("note", note_command))
    app.add_handler(CommandHandler("excalidraw", excalidraw_command))
    app.add_handler(CommandHandler("ss", ss_command))
    app.add_handler(CommandHandler("diagram", ss_command))
    app.add_handler(CommandHandler("fistbump", fistbump_command))
    app.add_handler(CommandHandler("stretch", stretch_command))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_chat_message))

    return app
