"""Tests for permission_delivery.py, the single approval path shared by the
popup, game window, Mission Control dashboard and Telegram bot."""

import json
import subprocess
import time

import pytest

import antigravity_status as ags
import permission_delivery as pd
import status_store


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


class TestClaudeDelivery:
    @pytest.fixture
    def fake_run(self, monkeypatch):
        calls = []

        def install(stdout="", exc=None):
            def _run(cmd, **kwargs):
                calls.append(cmd)
                if exc is not None:
                    raise exc
                return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
            monkeypatch.setattr(pd.subprocess, "run", _run)
            return calls

        return install

    @pytest.mark.parametrize("stdout,status,ok", [
        ("SENT:1\n", pd.STATUS_SENT, True),
        ("FOCUS_DENIED\n", pd.STATUS_FOCUS_DENIED, False),
        ("NOT_FOUND\n", pd.STATUS_NOT_FOUND, False),
        ("ERROR:boom\n", pd.STATUS_ERROR, False),
        ("", pd.STATUS_ERROR, False),
    ])
    def test_surfaces_script_result(self, status_dir, fake_run, stdout, status, ok):
        calls = fake_run(stdout=stdout)
        session = write_record(status_dir, alertChoices=["1", "2", "3"])
        result = pd.deliver(session, "allow")
        assert (result.ok, result.status) == (ok, status)
        assert calls[0][-2:] == ["-Answer", "1"]
        assert calls[0][calls[0].index("-ShellPid") + 1] == "4242"

    def test_timeout_is_an_error_not_success(self, status_dir, fake_run):
        fake_run(exc=subprocess.TimeoutExpired("powershell.exe", 1))
        session = write_record(status_dir)
        result = pd.deliver(session, "deny")
        assert not result.ok and result.status == pd.STATUS_ERROR

    def test_stale_snapshot_cannot_answer_next_prompt(self, status_dir, fake_run):
        calls = fake_run(stdout="SENT:y\n")
        snapshot = write_record(status_dir, updatedAt=time.time() - 30)
        write_record(status_dir, updatedAt=time.time())  # a newer prompt replaced it
        result = pd.deliver(snapshot, "allow")
        assert not result.ok
        assert calls == []

    def test_resolved_session_is_not_typed_into(self, status_dir, fake_run):
        calls = fake_run(stdout="SENT:y\n")
        session = write_record(status_dir)
        write_record(status_dir, status="running", updatedAt=session.updated_at)
        assert not pd.deliver(session, "allow").ok
        assert calls == []

    def test_deliver_async_reports_via_callback(self, status_dir, fake_run):
        fake_run(stdout="SENT:y\n")
        session = write_record(status_dir)
        results = []
        pd.deliver_async(session, "allow", results.append).join(timeout=5)
        assert results and results[0].ok


def test_qt_relay_returns_result_on_gui_thread(monkeypatch):
    import threading

    from PySide6.QtWidgets import QApplication

    from ui import permission_relay

    app = QApplication.instance() or QApplication([])
    worker_threads = []

    def fake_deliver(session, choice):
        worker_threads.append(threading.current_thread())
        return pd._result(pd.STATUS_FOCUS_DENIED, "no focus", "y")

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
    assert result.status == pd.STATUS_FOCUS_DENIED
    assert callback_thread is threading.main_thread()
    assert worker_threads[0] is not threading.main_thread()


def test_popup_card_reenables_buttons_after_failed_delivery(monkeypatch):
    from PySide6.QtWidgets import QApplication

    import ui.permission_popup as popup

    QApplication.instance() or QApplication([])
    captured = []
    monkeypatch.setattr(popup, "deliver_in_background",
                        lambda session, token, on_done: captured.append((token, on_done)))
    card = popup.PermissionCard(make_session(alert_choices=["1", "2", "3"]))
    card._on_choice("1")
    assert captured[0][0] == "1"
    assert not any(b.isEnabled() for b in card._buttons)
    card._on_choice("3")  # double click while in flight: ignored
    assert len(captured) == 1

    captured[0][1](pd._result(pd.STATUS_FOCUS_DENIED, "no focus", "1"))
    assert all(b.isEnabled() for b in card._buttons)
    assert "focus" in card._error_label.text().lower()
    card.deleteLater()


class TestResponsePathConfinement:
    @pytest.mark.parametrize("session_id", ["../evil", r"..\evil", "a/b", "C:x", "", "a b", "x" * 300])
    def test_rejects_unsafe_session_ids(self, status_dir, session_id):
        assert pd.response_path(session_id, "a" * 32) is None

    @pytest.mark.parametrize("request_id", ["", "../x", "ABCDEF0123456789", "short", "g" * 32])
    def test_rejects_unsafe_request_ids(self, status_dir, request_id):
        assert pd.response_path("s1", request_id) is None

    def test_safe_ids_stay_inside_status_dir(self, status_dir):
        path = pd.response_path("conv-1_x", "a" * 32)
        assert path.parent == status_dir.resolve()
        assert path.name == f"_perm_response_conv-1_x_{'a' * 32}.json"

    def test_crafted_record_writes_nothing_outside(self, status_dir):
        # The file name is innocent; the sessionId inside it is the attack.
        (status_dir / "crafted.json").write_text(json.dumps({
            "sessionId": "../../pwn", "status": "permission", "tool": "antigravity",
            "alertChoices": ["allow", "deny"], "permRequestId": "a" * 32,
            "updatedAt": time.time(),
        }), encoding="utf-8")
        session = status_store.get_sessions()[0]
        result = pd.deliver(session, "allow")
        assert not result.ok
        assert not list(status_dir.parent.rglob("_perm_response_*"))
        # Where "../../pwn" would have landed (non-recursive: siblings belong
        # to other tests).
        assert not list(status_dir.parent.parent.glob("*pwn*"))


def test_ambiguous_window_is_surfaced_not_success():
    result = pd._parse_script_output("AMBIGUOUS_WINDOW:4\n", "y")
    assert not result.ok and result.status == pd.STATUS_AMBIGUOUS
