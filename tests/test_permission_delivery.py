"""Tests for permission_delivery.py, the single approval path shared by the
popup, Mission Control dashboard and Telegram bot."""

import json
from pathlib import Path
import threading
import time

import pytest

import antigravity_status as ags
import permission_delivery as pd
import status_store
import widget_status as ws


def make_session(**overrides):
    fields = dict(
        session_id="s1",
        project="widget",
        cwd="C:/widget",
        task="",
        status="permission",
        display_status="permission",
        started_at=1.0,
        updated_at=2.0,
        shell_pid=4242,
        tool="claude",
    )
    fields.update(overrides)
    return status_store.Session(**fields)


def test_text_the_hooks_cut_is_recognised(status_dir, monkeypatch):
    assert pd.HOOK_ALERT_LIMIT_CHARS == ws.MAX_ALERT_FULL_CHARS == ags.MAX_ALERT_FULL_CHARS
    assert not pd.is_request_text_cut(make_session(alert_full="Bash: ls"))
    assert not pd.is_request_text_cut(make_session(alert_full="x" * 1999, alert="x…"))
    assert pd.is_request_text_cut(make_session(alert_full="x" * 2000))
    assert pd.is_request_text_cut(make_session(alert="only the short form…"))

    # The real Antigravity hook shortens long commands and marks it.
    monkeypatch.setattr(ags, "_wait_for_perm_response", lambda *a: written.append(status_store.get_sessions()[0]) or "deny")
    monkeypatch.setattr(ags, "respond", lambda *a: None)
    written = []
    path, record = ags.load_or_create("s1", "C:/widget", time.time(), 0)
    ags._handle_gated_tool(path, record, "s1", "run_command", {"CommandLine": "echo hi " * 40 + "&& del x"})
    assert "del x" not in written[0].alert_full
    assert pd.is_request_text_cut(written[0])


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    directory.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", directory)
    monkeypatch.setattr(ags, "STATUS_DIR", directory)
    return directory


def write_record(status_dir, **fields):
    record = {
        "sessionId": "s1",
        "status": "permission",
        "project": "widget",
        "tool": "claude",
        "shellPid": 4242,
        "alertFull": "Bash: ls",
        "updatedAt": time.time(),
    }
    record.update(fields)
    (status_dir / f"{record['sessionId']}.json").write_text(json.dumps(record), encoding="utf-8")
    return next(s for s in status_store.get_sessions() if s.session_id == record["sessionId"])


class TestResolveToken:
    def test_bracket_menu_raw_tokens_pass_through(self):
        s = make_session(alert_choices=["y", "n", "always"])
        assert pd.resolve_token(s, "always") == "always"
        assert pd.resolve_token(s, "N") == "n"

    def test_bracket_menu_generic_maps_to_plain_yes_no(self):
        s = make_session(alert_choices=["always", "yes", "no"])
        assert pd.resolve_token(s, "allow") == "yes"  # never widens to "always"
        assert pd.resolve_token(s, "deny") == "no"

    def test_numbered_menu_allow_first_deny_last(self):
        s = make_session(alert_choices=["1", "2", "3"])
        assert pd.resolve_token(s, "allow") == "1"
        assert pd.resolve_token(s, "deny") == "3"
        assert pd.resolve_token(s, "2") == "2"

    def test_single_numbered_option_is_refused(self):
        s = make_session(alert_choices=["1"])
        assert pd.resolve_token(s, "allow") is None
        assert pd.resolve_token(s, "deny") is None

    def test_no_choices_falls_back_to_y_n(self):
        s = make_session(alert_choices=None)
        assert pd.resolve_token(s, "allow") == "y"
        assert pd.resolve_token(s, "deny") == "n"

    def test_unknown_or_unsafe_tokens_are_refused(self):
        s = make_session(alert_choices=["y", "n"])
        assert pd.resolve_token(s, "always") is None  # not offered by this prompt
        assert pd.resolve_token(s, "y{ENTER}rm") is None
        unsafe = make_session(alert_choices=["y{enter}", "n"])
        assert pd.resolve_token(unsafe, "y{enter}") is None

    def test_bracket_menu_without_plain_yes_refuses_generic_allow(self):
        s = make_session(alert_choices=["always", "skip"])
        assert pd.resolve_token(s, "allow") is None


class TestFingerprint:
    def test_changes_with_request_id_and_session(self):
        a = make_session(tool="antigravity", perm_request_id="r1")
        b = make_session(tool="antigravity", perm_request_id="r2")
        c = make_session(tool="antigravity", perm_request_id="r1", session_id="s2")
        assert len({pd.prompt_fingerprint(x) for x in (a, b, c)}) == 3
        assert len(pd.prompt_fingerprint(a)) == pd.FINGERPRINT_CHARS


class TestAntigravityDelivery:
    def test_writes_nonce_bound_response_atomically(self, status_dir):
        session = write_record(
            status_dir, tool="antigravity", alertChoices=["allow", "deny"], permRequestId="1111111111111111"
        )
        result = pd.deliver(session, "allow")
        assert result.ok and result.status == pd.STATUS_SENT
        data = json.loads((status_dir / "_perm_response_s1_1111111111111111.json").read_text(encoding="utf-8"))
        assert data == {"decision": "allow", "requestId": "1111111111111111"}
        assert not [p for p in status_dir.iterdir() if ".tmp" in p.name]

    def test_hook_accepts_what_delivery_writes(self, status_dir):
        session = write_record(
            status_dir, tool="antigravity", alertChoices=["allow", "deny"], permRequestId="2222222222222222"
        )
        assert pd.deliver(session, "allow").ok
        assert ags._wait_for_perm_response("s1", "2222222222222222") == "allow"

    def test_refuses_without_request_id(self, status_dir):
        session = write_record(status_dir, tool="antigravity", alertChoices=["allow", "deny"])
        result = pd.deliver(session, "allow")
        assert not result.ok
        assert not list(status_dir.glob("_perm_response_*"))


REQUEST_ID = "c" * 32


@pytest.fixture
def no_processes(monkeypatch):
    """Fails the test if anything tries to start a process - the approval
    path must never fall back to focusing and typing into a terminal."""
    def _refuse(*args, **kwargs):
        raise AssertionError(f"approval path started a process: {args!r}")

    monkeypatch.setattr(pd.subprocess, "run", _refuse)
    monkeypatch.setattr(pd.subprocess, "Popen", _refuse)


@pytest.fixture
def hook_side(status_dir, monkeypatch):
    """The real Claude Code hook's polling code, pointed at the test dir."""
    monkeypatch.setattr(ws, "STATUS_DIR", status_dir)
    monkeypatch.setattr(ws, "PERMISSION_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(ws, "widget_is_running", lambda: True)
    return ws


def claude_prompt(status_dir, **fields):
    defaults = dict(alertChoices=["allow", "deny"], permRequestId=REQUEST_ID)
    defaults.update(fields)
    return write_record(status_dir, **defaults)


def run_hook_wait(session_id, request_id, offered=("allow", "deny"), wait=3):
    found = {}

    def _wait():
        found["decision"] = ws.wait_for_permission_response(session_id, request_id, wait, list(offered))

    thread = threading.Thread(target=_wait, daemon=True)
    thread.start()
    return thread, found


class TestClaudeDelivery:
    def test_hook_receives_what_delivery_writes(self, status_dir, hook_side, no_processes):
        session = claude_prompt(status_dir)
        thread, found = run_hook_wait("s1", REQUEST_ID)
        result = pd.deliver(session, "allow")
        thread.join(5)
        assert result.ok and result.status == pd.STATUS_SENT
        assert found["decision"] == "allow"
        assert not list(status_dir.glob("_perm_response_*"))

    def test_generic_deny_reaches_hook_as_deny(self, status_dir, hook_side, no_processes):
        session = claude_prompt(status_dir)
        thread, found = run_hook_wait("s1", REQUEST_ID)
        assert pd.deliver(session, "deny").ok
        thread.join(5)
        assert found["decision"] == "deny"

    def test_always_only_when_offered_and_never_from_generic_allow(self, status_dir, hook_side, no_processes):
        session = claude_prompt(status_dir, alertChoices=["allow", "always", "deny"])
        assert pd.resolve_token(session, "allow") == "allow"  # one-tap never widens
        thread, found = run_hook_wait("s1", REQUEST_ID, offered=("allow", "always", "deny"))
        assert pd.deliver(session, "always").ok
        thread.join(5)
        assert found["decision"] == "always"

        plain = claude_prompt(status_dir, permRequestId="d" * 32)
        assert not pd.deliver(plain, "always").ok

    def test_unclaimed_answer_is_taken_back_and_reported(self, status_dir, monkeypatch, no_processes):
        # Nobody polls (the hook timed out or was killed): the answer must not
        # be reported as delivered, and must not linger for a later reader.
        monkeypatch.setattr(pd, "CLAUDE_ACK_TIMEOUT_SECONDS", 0.1)
        session = claude_prompt(status_dir)
        result = pd.deliver(session, "allow")
        assert not result.ok and result.status == pd.STATUS_EXPIRED
        assert not list(status_dir.glob("_perm_response_*"))

    def test_prompt_without_request_id_is_terminal_only(self, status_dir, no_processes):
        # Old hook install / widget down when the prompt fired: no hook is
        # listening, so nothing is written and nothing is typed.
        session = write_record(status_dir, alertChoices=["1", "2", "3"])
        result = pd.deliver(session, "allow")
        assert not result.ok and result.status == pd.STATUS_TERMINAL_ONLY
        assert not list(status_dir.glob("_perm_response_*"))
        assert not pd.is_remotely_answerable(session)

    def test_stale_snapshot_cannot_answer_next_prompt(self, status_dir, no_processes):
        snapshot = claude_prompt(status_dir)
        claude_prompt(status_dir, permRequestId="e" * 32)  # a newer prompt replaced it
        result = pd.deliver(snapshot, "allow")
        assert not result.ok
        assert not list(status_dir.glob("_perm_response_*"))

    def test_resolved_session_gets_no_answer(self, status_dir, no_processes):
        session = claude_prompt(status_dir)
        claude_prompt(status_dir, status="running")
        assert not pd.deliver(session, "allow").ok
        assert not list(status_dir.glob("_perm_response_*"))

    def test_deliver_async_reports_via_callback(self, status_dir, hook_side, no_processes):
        session = claude_prompt(status_dir)
        thread, _ = run_hook_wait("s1", REQUEST_ID)
        results = []
        pd.deliver_async(session, "allow", results.append).join(timeout=5)
        thread.join(5)
        assert results and results[0].ok


class TestNoTypingPath:
    def test_send_keys_helper_is_gone(self):
        root = Path(pd.__file__).resolve().parent
        assert not (root / "send_permission.ps1").exists()
        assert not hasattr(pd, "_send_keys_to_terminal")
        sources = list(root.glob("*.py")) + list(root.glob("*.ps1"))
        for folder in ("ui", "hooks", "companion"):
            sources += list((root / folder).rglob("*.py"))
        for path in sources:
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert "SendWait(" not in text, path
            assert "-Answer" not in text, path

    def test_focus_terminal_only_focuses(self, monkeypatch):
        calls = []
        monkeypatch.setattr(pd.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd))
        assert pd.focus_terminal(make_session(shell_pid=4242)) is True
        cmd = calls[0]
        assert Path(cmd[cmd.index("-File") + 1]).name == "focus_session.ps1"
        assert cmd[cmd.index("-ShellPid") + 1] == "4242"
        assert "-Answer" not in cmd

    @pytest.mark.parametrize("pid", [0, -1, None, "4242; calc"])
    def test_focus_terminal_refuses_bad_pids(self, monkeypatch, pid):
        monkeypatch.setattr(pd.subprocess, "Popen", lambda *a, **k: pytest.fail("started a process"))
        assert pd.focus_terminal(make_session(shell_pid=pid)) is False


def test_qt_relay_returns_result_on_gui_thread(monkeypatch):
    import threading

    from PySide6.QtWidgets import QApplication

    from ui import permission_relay

    app = QApplication.instance() or QApplication([])
    worker_threads = []

    def fake_deliver(session, choice):
        worker_threads.append(threading.current_thread())
        return pd._result(pd.STATUS_EXPIRED, "hook gone", "allow")

    monkeypatch.setattr(pd, "deliver", fake_deliver)
    seen = []
    permission_relay.deliver_in_background(make_session(), "allow",
                                           lambda r: seen.append((r, threading.current_thread())))
    deadline = time.time() + 5
    while not seen and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)

    assert seen, "callback never ran"
    result, callback_thread = seen[0]
    assert result.status == pd.STATUS_EXPIRED
    assert callback_thread is threading.main_thread()
    assert worker_threads[0] is not threading.main_thread()


def test_popup_card_reenables_buttons_after_failed_delivery(monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import ui.permission_popup as popup

    QApplication.instance() or QApplication([])
    captured = []
    monkeypatch.setattr(popup, "deliver_in_background",
                        lambda session, token, on_done: captured.append((token, on_done)))
    card = popup.PermissionCard(
        make_session(alert_full="Bash: ls", alert_choices=["allow", "deny"], perm_request_id=REQUEST_ID)
    )
    card.show()  # offscreen platform; an unseen request can't be approved
    QTest.qWait(30)
    card._on_choice("allow")
    assert captured[0][0] == "allow"
    assert not any(b.isEnabled() for b in card._buttons)
    card._on_choice("deny")  # double click while in flight: ignored
    assert len(captured) == 1

    captured[0][1](pd._result(pd.STATUS_EXPIRED, "hook gone", "allow"))
    assert all(b.isEnabled() for b in card._buttons)
    assert "terminal" in card._error_label.text().lower()
    card.deleteLater()


def test_popup_card_without_request_id_offers_focus_not_answers(monkeypatch):
    from PySide6.QtWidgets import QApplication

    import ui.permission_popup as popup

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(popup, "deliver_in_background",
                        lambda *a: pytest.fail("terminal-only card tried to deliver"))
    focused = []
    monkeypatch.setattr(pd, "focus_terminal", lambda session: focused.append(session.shell_pid) or True)

    card = popup.PermissionCard(make_session(alert_choices=["1", "2", "3"]))
    labels = [b.text() for b in card._buttons]
    assert labels == ["Focus terminal"]
    card._focus_btn.click()
    assert focused == [4242]
    card.deleteLater()


def test_popup_rebuilds_card_when_prompt_turns_terminal_only(status_dir, monkeypatch):
    from PySide6.QtWidgets import QApplication

    import ui.permission_popup as popup

    QApplication.instance() or QApplication([])
    live = claude_prompt(status_dir)
    window = popup.PermissionPopup([live])
    assert [b.text() for b in window._cards["s1"]._buttons] == ["Allow", "Deny"]

    # The hook's wait ran out: same session, no request id any more.
    write_record(status_dir, alertChoices=[])
    window._auto_refresh()
    assert [b.text() for b in window._cards["s1"]._buttons] == ["Focus terminal"]
    window.close()
    window.deleteLater()


class TestResponsePathConfinement:
    @pytest.mark.parametrize("session_id", ["../evil", r"..\evil", "a/b", "C:x", "", "a b", "x" * 300, "abc\n"])
    def test_rejects_unsafe_session_ids(self, status_dir, session_id):
        assert pd.response_path(session_id, "a" * 32) is None

    @pytest.mark.parametrize("request_id", ["", "../x", "ABCDEF0123456789", "short", "g" * 32, "a" * 32 + "\n"])
    def test_rejects_unsafe_request_ids(self, status_dir, request_id):
        assert pd.response_path("s1", request_id) is None

    def test_safe_ids_stay_inside_status_dir(self, status_dir):
        path = pd.response_path("conv-1_x", "a" * 32)
        assert path.parent == status_dir.resolve()
        assert path.name == f"_perm_response_conv-1_x_{'a' * 32}.json"

    def test_crafted_record_writes_nothing_outside(self, status_dir):
        # The file name is innocent; the sessionId inside it is the attack.
        (status_dir / "crafted.json").write_text(json.dumps({
            "sessionId": "../../pwn", "status": "permission", "tool": "antigravity", "alertFull": "Bash: ls",
            "alertChoices": ["allow", "deny"], "permRequestId": "a" * 32,
            "updatedAt": time.time(),
        }), encoding="utf-8")
        session = status_store.get_sessions()[0]
        result = pd.deliver(session, "allow")
        assert not result.ok and "unsafe" in result.detail
        assert not list(status_dir.parent.rglob("_perm_response_*"))
        # Where "../../pwn" would have landed (non-recursive: siblings belong
        # to other tests).
        assert not list(status_dir.parent.parent.glob("*pwn*"))

