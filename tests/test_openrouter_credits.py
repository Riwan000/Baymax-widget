"""Tests for OpenRouter credits tracking and UI badge integration."""

import io
import json
import os
import urllib.error
import urllib.request

import pytest
from PySide6.QtWidgets import QApplication

import openrouter_credits


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


def test_format_currency():
    assert openrouter_credits.format_currency(None) == "N/A"
    assert openrouter_credits.format_currency(10.0) == "$10.00"
    assert openrouter_credits.format_currency(1.023) == "$1.02"
    assert openrouter_credits.format_currency(0.45) == "$0.45"
    assert openrouter_credits.format_currency(0.005) == "$0.005"
    assert openrouter_credits.format_currency(0.0) == "$0.00"


def test_get_api_key_from_env(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-testkey123456789")
    assert openrouter_credits.get_api_key() == "sk-or-v1-testkey123456789"


def test_get_api_key_from_config(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"openrouter_api_key": "sk-or-v1-savedkey"}), encoding="utf-8")
    monkeypatch.setattr(openrouter_credits, "CONFIG_FILE", cfg_file)

    assert openrouter_credits.get_api_key() == "sk-or-v1-savedkey"


def test_save_api_key(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    monkeypatch.setattr(openrouter_credits, "CONFIG_FILE", cfg_file)

    openrouter_credits.save_api_key("sk-or-v1-newlysaved")
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert data["openrouter_api_key"] == "sk-or-v1-newlysaved"


def test_fetch_from_api_success(monkeypatch):
    class FakeResponse:
        def read(self):
            return json.dumps({
                "data": {
                    "total_credits": 10.0,
                    "total_usage": 8.5,
                }
            }).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5: FakeResponse())

    result = openrouter_credits._fetch_from_api("sk-or-v1-dummy")
    assert result["total_credits"] == 10.0
    assert result["total_usage"] == 8.5
    assert abs(result["remaining"] - 1.5) < 0.001


def test_fetch_from_api_403_fallback(monkeypatch):
    call_count = {"count": 0}

    def fake_urlopen(req, timeout=5):
        call_count["count"] += 1
        if "credits" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        # auth/key response
        class FakeKeyResp:
            def read(self):
                return json.dumps({
                    "data": {
                        "limit": 5.0,
                        "usage": 2.0,
                        "limit_remaining": 3.0,
                    }
                }).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass
        return FakeKeyResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = openrouter_credits._fetch_from_api("sk-or-v1-dummy")
    assert call_count["count"] == 2
    assert result["remaining"] == 3.0


def test_get_credits_tier_logic(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-dummy")

    def mock_fetch(key):
        return {"remaining": 5.0, "total_credits": 10.0, "total_usage": 5.0}

    monkeypatch.setattr(openrouter_credits, "_fetch_from_api", mock_fetch)
    openrouter_credits._fetch_worker(force=True)

    data = openrouter_credits.get_credits()
    assert data["status"] == "ok"
    assert data["remaining"] == 5.0
    assert data["tier"] == "normal"
    assert data["formatted"] == "$5.00"

    # Test warning tier (< 2.00)
    def mock_fetch_warn(key):
        return {"remaining": 1.25, "total_credits": 10.0, "total_usage": 8.75}

    monkeypatch.setattr(openrouter_credits, "_fetch_from_api", mock_fetch_warn)
    openrouter_credits._fetch_worker(force=True)

    data_warn = openrouter_credits.get_credits()
    assert data_warn["tier"] == "warn"
    assert data_warn["formatted"] == "$1.25"

    # Test critical tier (< 0.50)
    def mock_fetch_crit(key):
        return {"remaining": 0.20, "total_credits": 10.0, "total_usage": 9.80}

    monkeypatch.setattr(openrouter_credits, "_fetch_from_api", mock_fetch_crit)
    openrouter_credits._fetch_worker(force=True)

    data_crit = openrouter_credits.get_credits()
    assert data_crit["tier"] == "critical"
    assert data_crit["formatted"] == "$0.20"


def test_main_window_credits_badge(qapp, tmp_path, monkeypatch):
    import status_store
    directory = tmp_path / "widget-status"
    directory.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", directory)
    import ui.main_window as mw_mod
    monkeypatch.setattr(mw_mod, "WINDOW_STATE_PATH", directory / "_window.json")

    # Set mock credits
    monkeypatch.setattr(
        openrouter_credits,
        "get_credits",
        lambda force=False: {
            "status": "ok",
            "remaining": 1.02,
            "total_credits": 10.0,
            "total_usage": 8.98,
            "formatted": "$1.02",
            "tier": "warn",
        },
    )

    win = mw_mod.MainWindow()
    try:
        assert hasattr(win, "credits_button")
        win._update_openrouter_badge()
        assert "$1.02" in win.credits_button.text()
        assert win.credits_button.property("tier") == "warn"
    finally:
        win.deleteLater()
