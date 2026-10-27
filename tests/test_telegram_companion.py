"""Tests for Phase 2: Baymax Telegram Companion."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from companion.telegram_bridge import config
from companion.telegram_bridge.bot import is_authorized
from companion.telegram_bridge.watcher import SessionWatcher, execute_permission_answer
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


def test_execute_permission_answer_invalid():
    # If pid is 0, should safely return False
    assert execute_permission_answer(0, "y") is False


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
            turn_duration=40.0,
            turn_started_at=100.0,
        )

        with patch("status_store.get_sessions", return_value=[dummy_session]), \
             patch("companion.health.sensor.health_manager.update", return_value=[]):
            await watcher.poll_once()

        assert bot.send_message.called
        call_kwargs = bot.send_message.call_args[1]
        assert "Task Finished" in call_kwargs["text"]
        assert "Aegis-alpaca-hackathon" in call_kwargs["text"]

    asyncio.run(_run())
