"""Nobody approves a request they were not shown in full.

Two rules, on every surface: a text with a part missing can't be approved at
all, and a whole one only after its end has been on screen. Deny is never held
back. The bypass routes matter most: an old page, an old Telegram button or a
new surface must be refused by the code behind the buttons, too."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import antigravity_status as ags
import permission_delivery as pd
import status_store

ROOT = Path(__file__).resolve().parent.parent
REQUEST_ID = "a" * 32
LONG = "\n".join(f"line {i}" for i in range(400))


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    directory.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", directory)
    monkeypatch.setattr(pd, "CLAUDE_ACK_TIMEOUT_SECONDS", 0.05)
    status_store.clear_cache()
    return directory


@pytest.fixture
def pending(status_dir):
    """Writes a waiting prompt and returns it as the surfaces read it."""
    def _pending(session_id="s1", **over):
        record = {
            "sessionId": session_id, "tool": "claude", "status": "permission", "project": "widget",
            "alertChoices": ["allow", "always", "deny"], "permRequestId": REQUEST_ID, "shellPid": 42,
            "alert": "Bash: ls", "alertFull": "Bash\n【command】 ls", "alertCut": False,
            "updatedAt": time.time(), **over,
        }
        (status_dir / f"{session_id}.json").write_text(json.dumps(record), encoding="utf-8")
        status_store.clear_cache()
        return next(s for s in status_store.get_sessions() if s.session_id == session_id)
    return _pending


@pytest.fixture
def written(monkeypatch):
    """What reached a response file. An unclaimed one is taken back again, so
    looking at the folder afterwards would prove nothing."""
    decisions = []
    real = pd._write_response_file
    monkeypatch.setattr(pd, "_write_response_file",
                        lambda path, payload: decisions.append(payload["decision"]) or real(path, payload))
    return decisions


class TestDelivery:
    @pytest.mark.parametrize("tool", ["claude", "antigravity"])
    @pytest.mark.parametrize("choice", ["allow", "always", "ALLOW "])
    def test_a_cut_text_cannot_be_approved(self, pending, written, tool, choice):
        result = pd.deliver(pending(tool=tool, alertCut=True), choice)
        assert (result.ok, result.status) == (False, pd.STATUS_TEXT_CUT)
        assert written == []

    @pytest.mark.parametrize("choices, choice", [
        (["y", "n"], "y"), (["yes", "no"], "allow"), (["always", "n"], "always"),
    ])
    def test_other_words_for_yes_are_refused_too(self, pending, written, choices, choice):
        session = pending(tool="antigravity", alertCut=True, alertChoices=choices)
        assert pd.deliver(session, choice).status == pd.STATUS_TEXT_CUT
        assert written == []

    @pytest.mark.parametrize("tool", ["claude", "antigravity"])
    def test_a_cut_text_can_be_denied(self, pending, written, tool):
        pd.deliver(pending(tool=tool, alertCut=True), "deny")
        assert written == ["deny"]

    @pytest.mark.parametrize("choice", ["allow", "always", "deny"])
    def test_a_whole_text_gets_any_answer(self, pending, written, choice):
        pd.deliver(pending(), choice)
        assert written == [choice]

    def test_the_record_decides_not_the_callers_copy(self, pending, written):
        copy = pending()
        pending(alertCut=True)
        assert pd.deliver(copy, "allow").status == pd.STATUS_TEXT_CUT
        assert written == []

    @pytest.mark.parametrize("text", ["", "  \n", None])
    def test_a_missing_text_was_not_shown_either(self, pending, written, text):
        session = pending(alert=text, alertFull=text)
        assert pd.is_request_text_cut(session)
        assert pd.deliver(session, "allow").status == pd.STATUS_TEXT_CUT
        assert written == []

    def test_async_delivery_is_refused_too(self, pending, written):
        results = []
        pd.deliver_async(pending(alertCut=True), "allow", results.append).join(5)
        assert results[0].status == pd.STATUS_TEXT_CUT
        assert written == []


class TestWhatTheRefusalSays:
    def test_claude_code_is_sent_to_the_terminal(self, pending):
        assert "terminal" in pd.cut_notice(pending(alertCut=True))

    def test_antigravity_is_not(self, pending, status_dir, monkeypatch):
        """Its hook answers for the user, so its terminal never asks."""
        monkeypatch.setattr(ags, "STATUS_DIR", status_dir)
        monkeypatch.setattr(ags, "PERM_POLL_TIMEOUT", 0.05)
        monkeypatch.setattr(ags, "PERM_POLL_INTERVAL", 0.01)
        answers = []
        monkeypatch.setattr(ags, "respond", answers.append)
        path, record = ags.load_or_create("agy", "C:/x", time.time(), 0, tool="antigravity")
        ags._handle_gated_tool(path, record, "agy", "run_command", {"CommandLine": "echo hi " * 40})
        assert answers == [{"decision": "deny"}]

        session = pending(tool="antigravity", alertCut=True)
        notice = pd.cut_notice(session)
        assert "terminal" not in notice and "denied" in notice
        assert not pd.asks_in_terminal(session)
        assert pd.deliver(session, "allow").detail == notice


# --- Dashboard ----------------------------------------------------------------

@pytest.fixture
def client(status_dir):
    from fastapi.testclient import TestClient

    from companion.dashboard.server import create_app

    app = create_app(port=8765, token="t")
    return TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Rafiq-Token": "t"})


def answer(client, session, decision):
    body = {"decision": decision, "prompt_id": pd.prompt_fingerprint(session)}
    return client.post(f"/api/sessions/{session.session_id}/permission", json=body)


class TestDashboardEndpoint:
    @pytest.mark.parametrize("tool", ["claude", "antigravity"])
    def test_an_old_page_cannot_approve_a_cut_text(self, client, pending, written, tool):
        session = pending(tool=tool, alertCut=True)
        response = answer(client, session, "allow")
        assert response.status_code == 409
        assert response.json()["detail"] == pd.cut_notice(session)
        assert written == []

    def test_a_cut_text_can_be_denied(self, client, pending, written):
        answer(client, pending(alertCut=True), "deny")
        assert written == ["deny"]

    def test_a_refusal_by_delivery_itself_is_a_409(self, client, pending, monkeypatch):
        # The text can turn out cut between the endpoint's look and delivery's.
        monkeypatch.setattr(pd, "deliver", lambda *a: pd._result(pd.STATUS_TEXT_CUT, "cut"))
        assert answer(client, pending(), "allow").status_code == 409

    def test_the_page_is_told_why_and_where_to_answer(self, client, pending):
        cut = {"claude": pending("s1", alertCut=True), "antigravity": pending("s2", tool="antigravity", alertCut=True)}
        pending("s3")
        rows = {s["id"]: s for s in client.get("/api/sessions").json()}
        assert rows["s1"]["cut_notice"] == pd.cut_notice(cut["claude"])
        assert rows["s2"]["cut_notice"] == pd.cut_notice(cut["antigravity"])
        assert rows["s3"]["cut_notice"] == ""
        assert [rows[i]["asks_in_terminal"] for i in ("s1", "s2", "s3")] == [True, False, True]


# --- Telegram -------------------------------------------------------------------

def telegram_card(session):
    from companion.telegram_bridge.watcher import SessionWatcher

    bot = AsyncMock()
    with patch("companion.health.sensor.health_manager.update", return_value=[]):
        asyncio.run(SessionWatcher(bot=bot, target_chat_id=1).poll_once())
    return bot.send_message.call_args[1]


def actions(markup):
    return [b.callback_data.split(":")[1] for row in markup.inline_keyboard for b in row]


def tap(session, action, monkeypatch):
    from companion.telegram_bridge import bot

    monkeypatch.setattr(bot, "_authorized", lambda update: True)
    query = MagicMock(data=f"perm:{action}:{pd.prompt_fingerprint(session)}")
    query.answer, query.edit_message_text = AsyncMock(), AsyncMock()
    query.message.text = "the card"
    asyncio.run(bot.button_callback(MagicMock(callback_query=query), MagicMock()))
    return query.edit_message_text.call_args


# Whole for the hook and the PC, but too long for one Telegram message.
TOO_LONG_FOR_TELEGRAM = "Bash\n【command】 " + "x" * 5_000 + "; rm -rf ~/x"


class TestTelegram:
    def test_a_whole_request_can_be_approved(self, pending, written, monkeypatch):
        session = pending()
        assert actions(telegram_card(session)["reply_markup"]) == ["allow", "deny", "explain"]
        tap(session, "allow", monkeypatch)
        assert written == ["allow"]

    @pytest.mark.parametrize("over", [{"alertCut": True}, {"alertFull": TOO_LONG_FOR_TELEGRAM}])
    def test_a_cut_one_offers_no_approve(self, pending, over):
        card = telegram_card(pending(**over))
        assert actions(card["reply_markup"]) == ["deny", "explain"]
        assert "can't be approved" in card["text"].replace("&#x27;", "'")
        assert "terminal" in card["text"]
        assert "to approve" not in card["text"]

    @pytest.mark.parametrize("over", [{"alertCut": True}, {"alertFull": TOO_LONG_FOR_TELEGRAM}])
    def test_an_old_approve_button_is_refused_and_deny_stays(self, pending, written, monkeypatch, over):
        session = pending(**over)
        edit = tap(session, "allow", monkeypatch)
        assert written == []
        assert edit[0][0].startswith("the card")
        assert "can't be approved" in edit[0][0] and "Approved" not in edit[0][0]
        # Editing a message drops its buttons unless they are sent again.
        assert actions(edit[1]["reply_markup"]) == ["deny", "explain"]

        tap(session, "deny", monkeypatch)
        assert written == ["deny"]

    def test_the_refused_card_still_fits_one_message(self, pending, monkeypatch):
        session = pending(alertFull=TOO_LONG_FOR_TELEGRAM)
        import html
        import re

        text = html.unescape(re.sub(r"</?(?:b|pre|code)>", "", telegram_card(session)["text"]))
        added = tap(session, "allow", monkeypatch)[0][0].removeprefix("the card")
        assert len((text + added + "\n\nresult " + "x" * 100).encode("utf-16-le")) // 2 <= 4096

    def test_antigravity_is_not_sent_to_a_terminal(self, pending):
        for over in ({"alertCut": True}, {"alertFull": TOO_LONG_FOR_TELEGRAM}):
            assert "terminal" not in telegram_card(pending(tool="antigravity", **over))["text"]


# --- Popup ----------------------------------------------------------------------

@pytest.fixture
def popup(status_dir, monkeypatch):
    from PySide6.QtWidgets import QApplication

    import ui.permission_popup as module

    QApplication.instance() or QApplication([])
    module._read_prompts.clear()
    sent = []
    monkeypatch.setattr(module, "deliver_in_background",
                        lambda session, token, on_done: sent.append((session.session_id, token)))
    opened = []

    def _open(show=True):
        window = module.PermissionPopup(status_store.get_sessions())
        window.sent = sent
        opened.append(window)
        if show:
            window.position_above(100, 700)
            window.show()  # offscreen platform: nothing appears
            settle()
        return window

    yield _open
    for window in opened:
        window._refresh_timer.stop()
        window.close()
        window.deleteLater()
    module._read_prompts.clear()


def settle():
    from PySide6.QtTest import QTest

    # In rounds: a card is laid out, painted and only then checked, each in a
    # later turn of the event loop. On a busy PC one turn can outlast a single
    # wait, which then ends before the check has run.
    for _ in range(5):
        QTest.qWait(10)


def wait_for_approval(card):
    """For a card that should become approvable: however slow the PC is, only
    one that never does may fail the test."""
    from PySide6.QtTest import QTest

    deadline = time.monotonic() + 5
    while not buttons(card)["Allow"]:
        assert time.monotonic() < deadline, "the card never became approvable"
        QTest.qWait(10)


def buttons(card):
    return {b.text(): b.isEnabled() for b in card._buttons}


def scroll_to_end(card):
    bar = card._text_view.verticalScrollBar()
    bar.setValue(bar.maximum())
    settle()


class TestPopup:
    def test_a_short_request_needs_no_scrolling(self, pending, popup):
        pending()
        card = popup()._cards["s1"]
        wait_for_approval(card)
        assert buttons(card) == {"Allow": True, "Always": True, "Deny": True}
        assert not card._hint_label.isVisible()
        card._btn_always.click()
        assert card.window().sent == [("s1", "always")]

    def test_a_long_one_waits_for_its_end(self, pending, popup):
        pending(alertFull=LONG)
        card = popup()._cards["s1"]
        assert buttons(card) == {"Allow": False, "Always": False, "Deny": True}
        assert card._hint_label.isVisible() and "Scroll to the end" in card._hint_label.text()
        bar = card._text_view.verticalScrollBar()
        bar.setValue(bar.maximum() - 60)
        settle()
        assert buttons(card)["Allow"] is False
        place = card._btn_allow.mapToGlobal(card._btn_allow.rect().topLeft())
        scroll_to_end(card)
        wait_for_approval(card)
        assert buttons(card) == {"Allow": True, "Always": True, "Deny": True}
        assert not card._hint_label.isVisible()
        card.window()._auto_refresh()
        settle()
        # Nothing moved under a pointer that was already there.
        assert card._btn_allow.mapToGlobal(card._btn_allow.rect().topLeft()) == place

    def test_deny_never_waits(self, pending, popup):
        pending(alertFull=LONG)
        card = popup()._cards["s1"]
        card._btn_deny.click()
        assert card.window().sent == [("s1", "deny")]

    def test_the_handler_itself_refuses(self, pending, popup):
        pending(alertFull=LONG)
        pending("s2", alertCut=True)
        window = popup()
        for card in window._cards.values():
            for token in ("allow", "always", "ALLOW", "y"):
                card._on_choice(token)
        assert window.sent == []

    def test_nothing_is_read_before_it_is_on_screen(self, pending, popup):
        from PySide6.QtWidgets import QApplication

        pending()
        window = popup(show=False)
        card = window._cards["s1"]
        for size in ((0, 0), (300, 2000)):
            card._text_view.resize(*size)
            QApplication.processEvents()
            card._text_view._check_end()
        assert buttons(card) == {"Allow": False, "Always": False, "Deny": True}

    def test_a_card_below_the_fold_was_not_read(self, pending, popup):
        # Its text fits, but the list of cards is what has to be scrolled.
        for i in range(12):
            pending(f"s{i:02}", permRequestId=f"{i:032x}", alertFull="Bash\n" + "\n".join("abcdefgh"))
        window = popup()
        first, *_, last = window._cards.values()
        wait_for_approval(first)
        assert buttons(last)["Allow"] is False
        bar = window._card_list.verticalScrollBar()
        bar.setValue(bar.maximum())
        wait_for_approval(last)

    def test_a_part_dragged_off_the_screen_was_not_read(self, pending, popup):
        pending()
        window = popup(show=False)
        window.move(100, 5_000)
        window.show()
        settle()
        assert buttons(window._cards["s1"])["Allow"] is False
        window.move(100, 100)
        settle()
        window._auto_refresh()
        settle()
        assert buttons(window._cards["s1"])["Allow"] is True

    def test_reading_survives_refreshes_failures_and_reopening(self, pending, popup):
        pending(alertFull=LONG)
        window = popup()
        card = window._cards["s1"]
        scroll_to_end(card)
        card._text_view.verticalScrollBar().setValue(0)
        window._auto_refresh()
        settle()
        assert window._cards["s1"] is card and buttons(card)["Allow"] is True
        card._on_choice("allow")
        assert not any(buttons(card).values())
        card._on_delivered(pd._result(pd.STATUS_ERROR, "x"))
        assert buttons(card) == {"Allow": True, "Always": True, "Deny": True}
        window.close()
        assert buttons(popup()._cards["s1"])["Allow"] is True

    def test_a_failed_denial_does_not_unlock_an_unread_request(self, pending, popup):
        pending(alertFull=LONG)
        card = popup()._cards["s1"]
        card._on_choice("deny")
        scroll_to_end(card)
        assert not any(buttons(card).values())  # still being sent
        card._read = False
        card._on_delivered(pd._result(pd.STATUS_ERROR, "x"))
        assert buttons(card) == {"Allow": False, "Always": False, "Deny": True}

    @pytest.mark.parametrize("change", [{"permRequestId": "b" * 32}, {"alertFull": LONG + "\nrm -rf ~/x"}])
    def test_a_changed_prompt_starts_over(self, pending, popup, change):
        pending(alertFull=LONG)
        window = popup()
        scroll_to_end(window._cards["s1"])
        pending(**{"alertFull": LONG, **change})
        window._auto_refresh()
        settle()
        card = window._cards["s1"]
        assert buttons(card) == {"Allow": False, "Always": False, "Deny": True}

    def test_a_prompt_that_turns_out_cut_loses_approve(self, pending, popup):
        pending()
        window = popup()
        pending(alertCut=True)
        window._auto_refresh()
        settle()
        assert "Allow" not in buttons(window._cards["s1"])

    @pytest.mark.parametrize("tool, offered", [("claude", ["Deny", "Focus terminal"]), ("antigravity", ["Deny"])])
    def test_a_cut_text_offers_no_approval(self, pending, popup, tool, offered):
        session = pending(tool=tool, alertCut=True, alertFull=LONG)
        card = popup()._cards["s1"]
        assert buttons(card) == dict.fromkeys(offered, True)
        assert card._cut_label.isVisible() and card._cut_label.text() == pd.cut_notice(session)
        scroll_to_end(card)
        assert buttons(card) == dict.fromkeys(offered, True)
        assert not card._hint_label.isVisible()

    def test_the_keyboard_can_scroll_and_then_approve(self, pending, popup):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        pending(alertFull=LONG)
        window = popup()
        window.activateWindow()
        settle()
        card = window._cards["s1"]
        for _ in range(3):
            if QApplication.focusWidget() is card._text_view:
                break
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
        assert QApplication.focusWidget() is card._text_view
        # No key reaches a button that is off.
        for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_A, Qt.Key_Y):
            QTest.keyClick(QApplication.focusWidget(), key)
        QTest.keyClick(card._text_view, Qt.Key_Tab)
        assert QApplication.focusWidget() is card._btn_deny
        QTest.keyClick(card._btn_deny, Qt.Key_Backtab, Qt.ShiftModifier)
        assert QApplication.focusWidget() is card._text_view
        assert window.sent == []

        QTest.keyClick(card._text_view, Qt.Key_PageDown)
        settle()
        assert buttons(card)["Allow"] is False
        QTest.keyClick(card._text_view, Qt.Key_End)
        settle()
        assert buttons(card)["Allow"] is True
        QTest.keyClick(card._text_view, Qt.Key_Tab)
        assert QApplication.focusWidget() is card._btn_allow
        QTest.keyClick(card._btn_allow, Qt.Key_Space)
        assert window.sent == [("s1", "allow")]
        assert QApplication.focusWidget() is card._text_view  # not another card's button


def screen(x, width, height, scale=1):
    return {"name": f"at{x}", "x": x, "y": 0, "width": width, "height": height,
            "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": scale}


@pytest.mark.parametrize("screens", [
    [screen(0, 426, 800)], [screen(0, 640, 360)], [screen(0, 683, 384)], [screen(0, 800, 600)],
    [screen(0, 1280, 720)], [screen(0, 1920, 1080)],
    [screen(0, 1000, 800), screen(1000, 1000, 800)],
    [screen(0, 1920, 1080), screen(1920, 1920, 1080)],
], ids=["426", "640", "683", "800", "1280", "1920", "two", "two scaled differently"])
def test_the_popup_fits_every_screen(screens, tmp_path, request):
    scaled = {"QT_SCREEN_SCALE_FACTORS": "at0=1.5;at1920=1"} if "differently" in request.node.name else {}
    (tmp_path / "screens.json").write_text(json.dumps({"screens": screens}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "popup_probe.py")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=tmp_path,
        env={**os.environ, **scaled, "QT_QPA_PLATFORM": "offscreen:configfile=screens.json", "PYTHONIOENCODING": "utf-8"},
    )
    assert result.returncode == 0, result.stdout + result.stderr[-2000:]


def test_only_delivery_writes_answers():
    """A second way to write one would go around every rule above."""
    sources = [p for folder in ("ui", "companion", "scripts") for p in (ROOT / folder).rglob("*.py")]
    sources += [p for p in ROOT.glob("*.py") if p.name != "permission_delivery.py"]
    for path in sources:
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert "_perm_response" not in text and "_write_response_file" not in text, path


# --- Mission Control page -------------------------------------------------------

def test_mission_control_page():
    """The real page in Chromium, with real mouse and keyboard events. In a
    process of its own, because Chromium must be loaded before Qt starts."""
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    result = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "mission_control_probe.py")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=ROOT,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"},
    )
    assert result.returncode == 0, result.stdout + result.stderr[-3000:]
