"""Tests for Phase 2: Rafiq Telegram Companion."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from companion.telegram_bridge import config
from companion.telegram_bridge.bot import is_authorized
from companion.telegram_bridge.watcher import SessionWatcher
import status_store


def test_telegram_config_save_load(tmp_path):
    test_file = tmp_path / "config.json"
    with patch("companion.telegram_bridge.config.CONFIG_FILE", test_file):
        config.save_config(bot_token="TEST_TOKEN_123", allowed_user_id=987654321)
        loaded = config.load_config()
        assert loaded["bot_token"] == "TEST_TOKEN_123"
        assert loaded["allowed_user_id"] == 987654321


def test_is_authorized():
    with patch("companion.telegram_bridge.config.load_config", return_value={"allowed_user_id": 12345}):
        assert is_authorized(12345) is True
        assert is_authorized(99999) is False


def test_session_watcher_permission_alert():
    import asyncio

    async def _run():
        bot = AsyncMock()
        watcher = SessionWatcher(bot=bot, target_chat_id=12345)

        dummy_session = status_store.Session(
            session_id="test_sess_1",
            project="HireHoo",
            cwd="C:/test",
            task="Testing migration",
            status="permission",
            display_status="permission",
            started_at=100.0,
            updated_at=105.0,
            alert="Run git push?",
            alert_full="Run git push origin master?",
            shell_pid=5432,
        )

        with patch("status_store.get_sessions", return_value=[dummy_session]), \
             patch("companion.health.sensor.health_manager.update", return_value=[]):
            await watcher.poll_once()

        assert bot.send_message.called
        call_kwargs = bot.send_message.call_args[1]
        assert call_kwargs["chat_id"] == 12345
        assert "Approval Required" in call_kwargs["text"]
        assert "HireHoo" in call_kwargs["text"]
        assert call_kwargs["reply_markup"] is not None
        # Buttons identify the pending prompt, never a raw shell pid.
        rows = call_kwargs["reply_markup"].inline_keyboard
        callback_data = [b.callback_data for row in rows for b in row]
        assert all("5432" not in d for d in callback_data)
        assert all(len(d.encode()) <= 64 for d in callback_data)

    asyncio.run(_run())


def test_session_watcher_completed_alert():
    import asyncio

    async def _run():
        bot = AsyncMock()
        watcher = SessionWatcher(bot=bot, target_chat_id=12345)

        dummy_session = status_store.Session(
            session_id="test_sess_2",
            project="Aegis-alpaca-hackathon",
            cwd="C:/test",
            task="Ran hedge optimization",
            status="done",
            display_status="done",
            started_at=100.0,
            updated_at=140.0,
            turn_duration=90.0,
            turn_started_at=100.0,
        )

        with patch("status_store.get_sessions", return_value=[dummy_session]), \
             patch("companion.health.sensor.health_manager.update", return_value=[]):
            await watcher.poll_once()

        assert bot.send_message.called
        call_kwargs = bot.send_message.call_args[1]
        # Completions now arrive in a single coalesced digest, not a per-event
        # "Task Finished" push.
        assert "Live Feed" in call_kwargs["text"]
        assert "Aegis-alpaca-hackathon" in call_kwargs["text"]

    asyncio.run(_run())


def test_session_watcher_short_turn_not_reported():
    """A turn under the duration bar must not produce any message (#2)."""
    import asyncio

    async def _run():
        bot = AsyncMock()
        watcher = SessionWatcher(bot=bot, target_chat_id=12345)

        quick = status_store.Session(
            session_id="test_sess_short",
            project="Widget",
            cwd="C:/test",
            task="Quick read",
            status="idle",
            display_status="idle",
            started_at=100.0,
            updated_at=110.0,
            turn_duration=8.0,
            turn_started_at=100.0,
        )

        with patch("status_store.get_sessions", return_value=[quick]), \
             patch("companion.health.sensor.health_manager.update", return_value=[]):
            await watcher.poll_once()

        assert not bot.send_message.called

    asyncio.run(_run())


def test_session_watcher_opencode_completion_filtered():
    """OpenCode rows never push completion/token spam (#3)."""
    import asyncio

    async def _run():
        bot = AsyncMock()
        watcher = SessionWatcher(bot=bot, target_chat_id=12345)

        oc = status_store.Session(
            session_id="oc_sess_1",
            project="OpenCode",
            cwd="C:/dev",
            task="Some background session",
            status="idle",
            display_status="idle",
            started_at=100.0,
            updated_at=140.0,
            turn_duration=300.0,
            turn_started_at=100.0,
            context_window=200_000,
            tool="opencode",
        )

        with patch("status_store.get_sessions", return_value=[oc]), \
             patch("companion.health.sensor.health_manager.update", return_value=[]):
            await watcher.poll_once()

        assert not bot.send_message.called

    asyncio.run(_run())


def test_session_watcher_digest_coalesces_multiple_events():
    """Several events in one cycle become one message, not a burst (#1)."""
    import asyncio

    async def _run():
        bot = AsyncMock()
        watcher = SessionWatcher(bot=bot, target_chat_id=12345)

        sessions = [
            status_store.Session(
                session_id=f"s{i}",
                project=f"Proj{i}",
                cwd="C:/test",
                task=f"Task {i}",
                status="done",
                display_status="done",
                started_at=100.0,
                updated_at=200.0 + i,
                turn_duration=120.0,
                turn_started_at=100.0 + i,
            )
            for i in range(3)
        ]

        with patch("status_store.get_sessions", return_value=sessions), \
             patch("companion.health.sensor.health_manager.update", return_value=["Posture check"]):
            await watcher.poll_once()

        # Three completions + one health alert => a single digest message.
        assert bot.send_message.call_count == 1
        text = bot.send_message.call_args[1]["text"]
        assert "Proj0" in text and "Proj2" in text
        assert "Posture check" in text

    asyncio.run(_run())


# --- Pairing & authorization --------------------------------------------------

import asyncio
import json
import time

from companion.telegram_bridge import bot, pairing
import permission_delivery


@pytest.fixture
def unpaired(tmp_path, monkeypatch):
    monkeypatch.delenv("TELEGRAM_USER_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(pairing, "PAIRING_FILE", tmp_path / "pairing.txt")
    pairing._reset_for_tests()
    yield tmp_path
    pairing._reset_for_tests()


def _update(user_id, chat_type="private", args=None, data=None):
    update = MagicMock()
    update.effective_user.id = user_id
    update.effective_chat.type = chat_type
    update.effective_chat.id = user_id
    update.message.reply_text = AsyncMock()
    update.message.reply_photo = AsyncMock()
    update.message.reply_to_message = None
    update.message.text = "hello"
    update.callback_query = None
    if data is not None:
        query = MagicMock()
        query.data = data
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        query.message.text = "card"
        query.message.reply_text = AsyncMock()
        query.from_user.id = user_id
        update.callback_query = query
    context = MagicMock()
    context.args = args or []
    context.bot.send_chat_action = AsyncMock()
    return update, context


def test_unpaired_bot_never_auto_binds(unpaired):
    assert bot.is_authorized(111) is False
    update, context = _update(111)
    asyncio.run(bot.start_command(update, context))
    assert config.load_config().get("allowed_user_id") is None
    reply = update.message.reply_text.call_args[0][0]
    assert "Unauthorized" in reply
    # A code now exists locally for the real owner, but was not revealed in chat.
    code = pairing._state["code"]
    assert code and code in (unpaired / "pairing.txt").read_text(encoding="utf-8")
    assert code not in reply


def test_pairing_code_is_single_use(unpaired):
    code = pairing.issue_code()
    update, context = _update(222, args=[code.lower()])
    asyncio.run(bot.start_command(update, context))
    assert config.load_config()["allowed_user_id"] == 222
    assert bot.is_authorized(222) is True
    assert not (unpaired / "pairing.txt").exists()

    # Same code again, from someone else: refused, binding unchanged.
    update2, context2 = _update(333, args=[code])
    asyncio.run(bot.start_command(update2, context2))
    assert config.load_config()["allowed_user_id"] == 222
    assert bot.is_authorized(333) is False
    assert pairing.redeem(333, code) is False


def test_pairing_rejects_wrong_expired_and_bruteforce(unpaired):
    now = time.time()
    code = pairing.issue_code(now=now)
    assert pairing.redeem(444, "WRONGCODE1", now=now) is False
    assert pairing.redeem(444, code, now=now + pairing.PAIRING_TTL_SECONDS + 1) is False
    assert config.load_config().get("allowed_user_id") is None

    code = pairing.issue_code(now=now)
    for _ in range(pairing.MAX_FAILURES_PER_USER):
        pairing.redeem(555, "WRONGCODE1", now=now)
    assert pairing.redeem(555, code, now=now) is False  # locked out
    assert pairing.redeem(666, code, now=now) is True   # owner unaffected


def test_ensure_code_does_not_rotate_valid_code(unpaired):
    first = pairing.ensure_code()
    assert pairing.ensure_code() == first


@pytest.mark.parametrize("handler", [
    bot.status_command, bot.projects_command, bot.fistbump_command,
    bot.stretch_command, bot.health_command, bot.water_command,
    bot.ss_command, bot.handle_chat_message,
])
def test_every_handler_refuses_unauthorized(unpaired, handler):
    config.save_config(allowed_user_id=1000)
    update, context = _update(2000)
    with patch.object(bot.health_manager.ergonomics, "log_water") as log_water:
        asyncio.run(handler(update, context))
    update.message.reply_text.assert_not_called()
    context.bot.send_chat_action.assert_not_called()
    log_water.assert_not_called()


def test_paired_user_refused_in_group_chat(unpaired):
    config.save_config(allowed_user_id=1000)
    update, context = _update(1000, chat_type="group")
    asyncio.run(bot.fistbump_command(update, context))
    update.message.reply_text.assert_not_called()


def _pending_session(tmp_path, monkeypatch):
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", status_dir)
    (status_dir / "agy.json").write_text(json.dumps({
        "sessionId": "agy-1", "tool": "antigravity", "status": "permission",
        "project": "p", "alertChoices": ["allow", "deny"], "permRequestId": "9999999999999999",
        "alertFull": "Tool: run_command — ls",
        "updatedAt": time.time(),
    }), encoding="utf-8")
    session = status_store.get_sessions()[0]
    return status_dir, permission_delivery.prompt_fingerprint(session)


def test_callback_refuses_unauthorized_user(unpaired, monkeypatch):
    config.save_config(allowed_user_id=1000)
    status_dir, fp = _pending_session(unpaired, monkeypatch)
    update, context = _update(2000, data=f"perm:allow:{fp}")
    with patch.object(permission_delivery, "deliver") as deliver:
        asyncio.run(bot.button_callback(update, context))
    deliver.assert_not_called()
    update.callback_query.edit_message_text.assert_not_called()
    assert not list(status_dir.glob("_perm_response_*"))


def test_callback_refuses_when_unpaired(unpaired, monkeypatch):
    status_dir, fp = _pending_session(unpaired, monkeypatch)
    update, context = _update(1000, data=f"perm:allow:{fp}")
    asyncio.run(bot.button_callback(update, context))
    assert not list(status_dir.glob("_perm_response_*"))


def test_callback_delivers_for_paired_owner(unpaired, monkeypatch):
    config.save_config(allowed_user_id=1000)
    status_dir, fp = _pending_session(unpaired, monkeypatch)
    update, context = _update(1000, data=f"perm:allow:{fp}")
    asyncio.run(bot.button_callback(update, context))
    written = json.loads((status_dir / "_perm_response_agy-1_9999999999999999.json").read_text(encoding="utf-8"))
    assert written == {"decision": "allow", "requestId": "9999999999999999"}


def test_stale_callback_cannot_answer_new_prompt(unpaired, monkeypatch):
    config.save_config(allowed_user_id=1000)
    status_dir, old_fp = _pending_session(unpaired, monkeypatch)
    record = json.loads((status_dir / "agy.json").read_text(encoding="utf-8"))
    record["permRequestId"] = "aaaaaaaaaaaaaaaa"  # a newer prompt replaced the old one
    (status_dir / "agy.json").write_text(json.dumps(record), encoding="utf-8")

    update, context = _update(1000, data=f"perm:allow:{old_fp}")
    asyncio.run(bot.button_callback(update, context))
    assert not list(status_dir.glob("_perm_response_*"))
    assert "No longer pending" in update.callback_query.edit_message_text.call_args[0][0]


def _claude_prompt_without_request_id(tmp_path, monkeypatch):
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", status_dir)
    (status_dir / "cc.json").write_text(json.dumps({
        "sessionId": "cc-1", "tool": "claude", "status": "permission", "project": "p",
        "shellPid": 4242, "alertChoices": ["1", "2", "3"], "updatedAt": time.time(),
    }), encoding="utf-8")
    session = status_store.get_sessions()[0]
    return status_dir, session


def _refuse_processes(monkeypatch):
    def _refuse(*args, **kwargs):
        raise AssertionError(f"Telegram approval started a process: {args!r}")

    monkeypatch.setattr(permission_delivery.subprocess, "run", _refuse)
    monkeypatch.setattr(permission_delivery.subprocess, "Popen", _refuse)


def test_watcher_offers_no_approve_for_terminal_only_prompt(unpaired, monkeypatch):
    _, session = _claude_prompt_without_request_id(unpaired, monkeypatch)
    telegram_bot = AsyncMock()
    watcher = SessionWatcher(bot=telegram_bot, target_chat_id=1000)
    with patch("companion.health.sensor.health_manager.update", return_value=[]):
        asyncio.run(watcher.poll_once())
    kwargs = telegram_bot.send_message.call_args[1]
    data = [b.callback_data for row in kwargs["reply_markup"].inline_keyboard for b in row]
    assert not any(d.startswith(("perm:allow:", "perm:deny:")) for d in data)
    assert "terminal" in kwargs["text"]


@pytest.mark.parametrize("action", ["allow", "deny"])
def test_callback_cannot_trigger_typing(unpaired, monkeypatch, action):
    # Even a hand-crafted callback for a Claude prompt with no request id
    # must neither type into the terminal nor write a response.
    config.save_config(allowed_user_id=1000)
    status_dir, session = _claude_prompt_without_request_id(unpaired, monkeypatch)
    _refuse_processes(monkeypatch)
    fp = permission_delivery.prompt_fingerprint(session)
    update, context = _update(1000, data=f"perm:{action}:{fp}")
    asyncio.run(bot.button_callback(update, context))
    assert "terminal" in update.callback_query.edit_message_text.call_args[0][0]
    assert not list(status_dir.glob("_perm_response_*"))


def test_pairing_code_never_logged(unpaired, caplog):
    import logging

    with caplog.at_level(logging.DEBUG, logger="rafiq.telegram"):
        code = pairing.issue_code()
    assert code not in caplog.text
    assert str(pairing.PAIRING_FILE) in caplog.text


def test_ollama_latency_defaults():
    from companion.brain import llm

    assert "localhost" not in llm.OLLAMA_BASE_URL
    assert llm.DEFAULT_KEEP_ALIVE == "15m"
    assert llm.DEFAULT_CODE_MODEL == llm.DEFAULT_CHAT_MODEL


def test_telegram_app_enables_concurrent_updates(unpaired):
    app = bot.create_telegram_app("123456:TEST_TOKEN")
    assert app.concurrent_updates > 1


def test_handle_chat_message_sends_typing_and_reply(unpaired):
    bot._CHAT_HISTORIES.clear()
    config.save_config(allowed_user_id=1000)
    update, context = _update(1000)
    update.message.text = "hey rafiq"

    with patch.object(bot.rafiq_graph, "invoke", return_value={"response": "Hey! Ready to help."}):
        asyncio.run(bot.handle_chat_message(update, context))

    context.bot.send_chat_action.assert_called()
    update.message.reply_text.assert_called_once_with("Hey! Ready to help.")
    assert len(bot._CHAT_HISTORIES[1000]) == 2


def test_typing_is_shown_even_when_the_reply_is_instant(unpaired, monkeypatch):
    def finished(loop, executor, func, *args):
        future = loop.create_future()
        future.set_result({"response": "Hey!"})
        return future

    monkeypatch.setattr(asyncio.BaseEventLoop, "run_in_executor", finished)
    bot._CHAT_HISTORIES.clear()
    config.save_config(allowed_user_id=1000)
    update, context = _update(1000)
    update.message.text = "hey rafiq"

    asyncio.run(bot.handle_chat_message(update, context))

    context.bot.send_chat_action.assert_called()
    update.message.reply_text.assert_called_once_with("Hey!")


def test_excalidraw_diagram_screenshot_flow(unpaired, tmp_path):
    from companion.brain import excalidraw_render, knowledge

    bot._CHAT_HISTORIES.clear()
    config.save_config(allowed_user_id=1000)

    storage = tmp_path / "excalidraw-storage.json"
    storage.write_text(
        json.dumps({
            "activePageId": "p-swe",
            "folders": [],
            "pages": [{
                "id": "p-swe",
                "name": "SWE",
                "elements": [
                    {
                        "id": "r1", "type": "rectangle", "x": 100, "y": 100,
                        "width": 500, "height": 300, "strokeColor": "#1e1e1e",
                        "backgroundColor": "#ffec99", "isDeleted": False,
                    },
                    {
                        "id": "t1", "type": "text", "x": 120, "y": 120,
                        "width": 300, "height": 40, "fontSize": 36,
                        "strokeColor": "#1e1e1e", "text": "Transformer Block 1",
                        "isDeleted": False,
                    },
                    {
                        "id": "a1", "type": "arrow", "x": 150, "y": 200,
                        "width": 120, "height": 0, "points": [[0, 0], [120, 0]],
                        "strokeColor": "#e03131", "endArrowhead": "arrow",
                        "isDeleted": False,
                    },
                    # Unrelated section far away on the same canvas
                    {
                        "id": "t2", "type": "text", "x": 20000, "y": 20000,
                        "width": 200, "height": 40, "fontSize": 24,
                        "strokeColor": "#1e1e1e", "text": "Unrelated section",
                        "isDeleted": False,
                    },
                ],
                "files": {},
            }],
        }),
        encoding="utf-8",
    )

    with patch.object(knowledge, "get_excalidraw_storage_path", return_value=storage):
        # 1. Natural-language diagram request sends PNG photo directly
        update, context = _update(1000)
        update.message.text = "Can you send me the transformer diagram in the swe page"
        with patch.object(bot.rafiq_graph, "invoke") as mock_llm:
            asyncio.run(bot.handle_chat_message(update, context))
        mock_llm.assert_not_called()
        update.message.reply_photo.assert_called_once()
        photo_kwargs = update.message.reply_photo.call_args[1]
        assert photo_kwargs["photo"].getvalue()[:8] == b"\x89PNG\r\n\x1a\n"
        assert "SWE" in photo_kwargs["caption"]
        assert "Transformer Block 1" in photo_kwargs["caption"]

        # 2. Quoted-reply follow-up ("Send the diagram") works even with empty history
        bot._CHAT_HISTORIES.clear()
        update2, context2 = _update(1000)
        update2.message.text = "Send the diagram"
        replied = MagicMock()
        replied.text = "In your Excalidraw 'SWE' notebook, the Transformer Block 1 diagram is available."
        update2.message.reply_to_message = replied
        asyncio.run(bot.handle_chat_message(update2, context2))
        update2.message.reply_photo.assert_called_once()

        # 3. Explicit /ss command works too
        update3, context3 = _update(1000, args=["SWE", "transformer"])
        asyncio.run(bot.ss_command(update3, context3))
        update3.message.reply_photo.assert_called_once()

        # 4. Spatial clustering isolates only the 3 Transformer elements, not the one at x=20000
        res = excalidraw_render.render_excalidraw_screenshot("transformer in swe")
        assert res["ok"] is True
        assert res["element_count"] == 3


def test_todo_command_adds_task(tmp_path):
    import asyncio
    from companion.brain import memory
    from companion.todo import TodoManager
    from companion.telegram_bridge import bot as bot_module

    db = tmp_path / "t.db"
    memory.init_db(db_path=db)
    manager = TodoManager(db_path=db, notes_dir=tmp_path / "notes")

    update = MagicMock()
    update.effective_user.id = 12345
    update.effective_chat.type = "private"
    update.message.reply_text = AsyncMock()
    context = MagicMock()
    context.args = ["Ship", "the", "PR"]

    with patch.object(bot_module, "is_authorized", return_value=True), \
         patch("companion.todo.get_todo_manager", return_value=manager):
        asyncio.run(bot_module.todo_command(update, context))

    assert manager.list_todos()[0]["title"] == "Ship the PR"
    assert "Added to your list" in update.message.reply_text.call_args[0][0]


def test_todo_command_lists_open(tmp_path):
    import asyncio
    from companion.brain import memory
    from companion.todo import TodoManager
    from companion.telegram_bridge import bot as bot_module

    db = tmp_path / "t.db"
    memory.init_db(db_path=db)
    manager = TodoManager(db_path=db, notes_dir=tmp_path / "notes")
    manager.add("Existing task", project="HireHoo")

    update = MagicMock()
    update.effective_user.id = 12345
    update.effective_chat.type = "private"
    update.message.reply_text = AsyncMock()
    context = MagicMock()
    context.args = []

    with patch.object(bot_module, "is_authorized", return_value=True), \
         patch("companion.todo.get_todo_manager", return_value=manager):
        asyncio.run(bot_module.todo_command(update, context))

    body = update.message.reply_text.call_args[0][0]
    assert "Existing task" in body
    assert "HireHoo" in body
