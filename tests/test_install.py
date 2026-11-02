"""Tests for install.py's Claude Code hook wiring."""

import json

import pytest

import install
import widget_status as ws


@pytest.fixture
def settings_path(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
    monkeypatch.setattr(install, "CLAUDE_SETTINGS_PATH", path)
    return path


def widget_hook(settings, event):
    for block in settings["hooks"][event]:
        for hook in block["hooks"]:
            if "widget_status.py" in hook["command"]:
                return hook
    return None


def test_registers_permission_request_as_a_blocking_hook(settings_path):
    assert install.install_claude(python_exe="C:/Python313/python.exe")
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    hook = widget_hook(settings, "PermissionRequest")
    assert hook["command"].endswith("permission-request")
    # Its stdout is the decision, so it can't be async; and Claude Code must
    # never kill it before its own longest wait is over.
    assert "async" not in hook
    assert hook["timeout"] > ws.MAX_PERMISSION_WAIT_SECONDS
    assert widget_hook(settings, "PreToolUse")["async"] is True


def test_every_registered_event_has_a_hook_handler():
    assert set(install.CLAUDE_HOOK_EVENTS.values()) <= set(ws.HANDLERS)


def test_reinstall_is_idempotent(settings_path, capsys):
    install.install_claude(python_exe="C:/Python313/python.exe")
    first = settings_path.read_text(encoding="utf-8")
    capsys.readouterr()
    install.install_claude(python_exe="C:/Python313/python.exe")
    assert settings_path.read_text(encoding="utf-8") == first
    assert "already up to date" in capsys.readouterr().out


def test_upgrades_a_wrongly_async_permission_hook_but_keeps_user_tuning(settings_path):
    install.install_claude(python_exe="C:/Python313/python.exe")
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    widget_hook(settings, "PermissionRequest").update({"async": True, "timeout": 5})
    widget_hook(settings, "Stop")["timeout"] = 9  # a user's own tweak
    settings_path.write_text(json.dumps(settings), encoding="utf-8")

    install.install_claude(python_exe="C:/Python313/python.exe")
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    hook = widget_hook(settings, "PermissionRequest")
    assert "async" not in hook and hook["timeout"] == install.PERMISSION_HOOK_TIMEOUT_SECONDS
    assert widget_hook(settings, "Stop")["timeout"] == 9
