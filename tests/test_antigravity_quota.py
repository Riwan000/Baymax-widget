"""Tests for antigravity_quota: Google Antigravity plan-quota reader.

No real network or discovery files: the opener is replaced with a fake and the
discovery directory is tmp_path. Same isolation approach as test_claude_quota.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
from pathlib import Path

import pytest

import antigravity_quota as aq

TOKEN = "csrf-secret-token-value-1234567890"


def _body(*, plan="Pro", frac=0.75, reset="2026-12-21T16:03:14Z", models=None,
          prompt_monthly=50000, prompt_avail=500):
    if models is None:
        models = [
            {"label": "Gemini Neon (High)", "modelId": "gemini-4-neon-high",
             "quotaInfo": {"remainingFraction": frac, "resetTime": reset}},
            {"label": "Gemini Carbon (Medium)", "modelId": "gemini-4-carbon-medium",
             "quotaInfo": {"remainingFraction": frac, "resetTime": reset}},
        ]
    return {
        "userStatus": {
            "name": "Test User",
            "email": "test@example.com",
            "planStatus": {
                "planInfo": {"planName": plan, "monthlyPromptCredits": prompt_monthly,
                             "monthlyFlowCredits": 150000},
                "availablePromptCredits": prompt_avail,
                "availableFlowCredits": 100,
            },
            "cascadeModelConfigData": {"clientModelConfigs": models},
        }
    }


def _disc(directory: Path, port: int, *, token=TOKEN, pid=4242, mtime=None, raw=None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"hub_{port}.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    else:
        path.write_text(json.dumps({
            "pid": pid, "httpsPort": 0, "httpPort": port,
            "lsVersion": "2.42.0", "csrfToken": token,
        }), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Fresh cache/listeners, a guard against the real opener, and a worker
    stub so get_quota() never spawns a background thread in tests."""
    aq.reset_cache()
    monkeypatch.setattr(aq, "_opener", None)
    monkeypatch.setattr(aq, "_listeners", [])
    monkeypatch.setattr(aq, "_is_fetching", False)
    starts = []
    monkeypatch.setattr(aq, "_start_worker", lambda directory=None: starts.append(directory))
    yield tmp_path
    aq.reset_cache()


def test_ok_parses_plan_credits_and_models(isolated, monkeypatch):
    calls = []

    def fake(port, token, timeout=5.0):
        calls.append((port, token))
        return "ok", _body(frac=0.97897)

    monkeypatch.setattr(aq, "_request_usage", fake)
    _disc(isolated, 62302)
    expected_time = time.time()
    result = aq._refresh_now(isolated)

    assert calls == [(62302, TOKEN)]
    assert result["status"] == "ok" and result["error"] is None
    assert result["plan"] == "Pro"
    assert result["tier"] == "normal"
    assert result["credits"] == {
        "prompt": {"available": 500, "monthly": 50000},
        "flow": {"available": 100, "monthly": 150000},
    }
    assert result["worst_remaining_fraction"] == pytest.approx(0.97897)
    assert result["next_reset"] == "2026-12-21T16:03:14Z"
    assert result["formatted"] == "2% used"
    assert result["models"][0] == {
        "label": "Gemini Neon (High)",
        "model_id": "gemini-4-neon-high",
        "remaining_fraction": pytest.approx(0.97897),
        "reset_time": "2026-12-21T16:03:14Z",
    }
    assert len(result["models"]) == 2
    assert result["last_updated"] >= expected_time


@pytest.mark.parametrize("frac,expected", [
    (0.50, "normal"), (0.31, "normal"), (0.30, "warn"),
    (0.11, "warn"), (0.10, "critical"), (0.0, "critical"),
])
def test_tier_thresholds(frac, expected):
    assert aq._parse_status(_body(frac=frac))["tier"] == expected


def test_formatted_shows_used_percent_of_tightest_model(isolated, monkeypatch):
    monkeypatch.setattr(aq, "_request_usage", lambda port, token, timeout=5.0: ("ok", _body(frac=0.25)))
    _disc(isolated, 62302)
    assert aq._refresh_now(isolated)["formatted"] == "75% used"


def test_malformed_rows_are_skipped():
    models = [
        {"label": "Good", "modelId": "m1",
         "quotaInfo": {"remainingFraction": 0.5, "resetTime": "2026-12-21T16:03:14Z"}},
        {"label": "NaN", "quotaInfo": {"remainingFraction": float("nan")}},
        {"label": "TooBig", "quotaInfo": {"remainingFraction": 1.5}},
        {"label": "BadType", "quotaInfo": {"remainingFraction": "0.4"}},
        {"label": "", "quotaInfo": {"remainingFraction": 0.2}},
        "not-a-dict",
        {"label": "NoQuota"},
        {"label": "BadReset", "quotaInfo": {"remainingFraction": 0.9, "resetTime": "not-a-date"}},
    ]
    parsed = aq._parse_status(_body(models=models))
    assert parsed["status"] == "ok"
    assert [m["label"] for m in parsed["models"]] == ["Good", "BadReset"]
    assert parsed["worst_remaining_fraction"] == pytest.approx(0.5)
    assert parsed["models"][1]["reset_time"] is None
    assert parsed["next_reset"] == "2026-12-21T16:03:14Z"


@pytest.mark.parametrize("body", [None, {}, {"userStatus": "x"}])
def test_invalid_response_shapes_fail_soft(body):
    parsed = aq._parse_status(body)
    assert parsed["status"] == "error" and parsed["error"] == "invalid_response"


def test_empty_but_shaped_status_is_ok_with_no_models():
    parsed = aq._parse_status({"userStatus": {}})
    assert parsed["status"] == "ok" and parsed["models"] == [] and parsed["plan"] is None


def test_no_discovery_files(isolated, monkeypatch):
    monkeypatch.setattr(aq, "_request_usage", lambda *a, **k: pytest.fail("no request expected"))
    result = aq._refresh_now(isolated)
    assert result["status"] == "no_server" and result["error"] == "no_discovery_file"
    assert result["models"] == [] and result["plan"] is None
    assert result["formatted"] == "no server"


def test_discovery_files_are_validated(isolated):
    _disc(isolated, 1001)
    _disc(isolated, 1002, raw='{"pid": 1, "httpPort": 0, "csrfToken": "abc"}')
    _disc(isolated, 1003, raw='{"pid": 1, "httpPort": 2003, "csrfToken": ""}')
    _disc(isolated, 1004, raw='{"pid": 1, "httpPort": 2004, "csrfToken": "a b"}')
    _disc(isolated, 1005, raw="not json")
    _disc(isolated, 1006, raw=json.dumps({"pid": 1, "httpPort": 2006,
                                          "csrfToken": "x" * (aq.MAX_DISCOVERY_BYTES + 10)}))
    found = aq.discovery_candidates(isolated)
    assert [c["port"] for c in found] == [1001]
    assert found[0]["token"] == TOKEN and found[0]["version"] == "2.42.0"


def test_newest_candidate_wins_and_dead_ports_are_skipped(isolated, monkeypatch):
    now = time.time()
    _disc(isolated, 5001, mtime=now - 100)
    _disc(isolated, 5002, mtime=now - 10)
    tried = []

    def fake(port, token, timeout=5.0):
        tried.append(port)
        if port == 5002:
            return "error", "unreachable"
        return "ok", _body(frac=0.8)

    monkeypatch.setattr(aq, "_request_usage", fake)
    result = aq._refresh_now(isolated)
    assert tried == [5002, 5001]
    assert result["status"] == "ok" and result["plan"] == "Pro"


def test_unauthorized_is_its_own_status_without_token_leak(isolated, monkeypatch, caplog):
    _disc(isolated, 6001)
    monkeypatch.setattr(aq, "_request_usage", lambda port, token, timeout=5.0: ("unauthorized", "http_401"))
    with caplog.at_level(logging.DEBUG):
        result = aq._refresh_now(isolated)
    assert result["status"] == "unauthorized" and result["error"] == "http_401"
    assert result["plan"] is None and result["models"] == []
    assert result["formatted"] == "re-auth"
    blob = json.dumps(result) + caplog.text + repr(result)
    assert TOKEN not in blob


def test_errors_keep_previous_numbers_and_no_server_clears(isolated, monkeypatch):
    _disc(isolated, 6101)
    outcomes = iter([
        ("ok", _body(frac=0.8)),
        ("error", "http_500"),
        ("error", "unreachable"),
    ])
    monkeypatch.setattr(aq, "_request_usage", lambda *a, **k: next(outcomes))

    good = aq._refresh_now(isolated)
    failed = aq._refresh_now(isolated)
    assert failed["status"] == "error" and failed["error"] == "http_500"
    assert failed["models"] == good["models"]
    assert failed["worst_remaining_fraction"] == pytest.approx(0.8)
    assert failed["formatted"] == "20% used"
    assert failed["tier"] == good["tier"]

    for f in isolated.glob("hub_*.json"):
        f.unlink()
    gone = aq._refresh_now(isolated)
    assert gone["status"] == "no_server"
    assert gone["models"] == [] and gone["plan"] is None
    assert gone["formatted"] == "no server"


def test_fetch_quota_caches_until_stale_and_force_refetches(isolated, monkeypatch):
    calls = []
    monkeypatch.setattr(aq, "_request_usage",
                        lambda port, token, timeout=5.0: calls.append(port) or ("ok", _body(frac=0.9)))
    _disc(isolated, 7001)
    first = aq.fetch_quota(directory=isolated)
    second = aq.fetch_quota(directory=isolated)
    assert first["status"] == "ok" and second["status"] == "ok"
    assert calls == [7001]

    aq._cached["last_updated"] -= aq.CACHE_TTL_SECONDS + 1
    aq.fetch_quota(directory=isolated)
    assert calls == [7001, 7001]

    aq.fetch_quota(force=True, directory=isolated)
    assert calls == [7001, 7001, 7001]


def test_get_quota_returns_cache_immediately_and_spawns_worker(isolated, monkeypatch):
    starts = []
    monkeypatch.setattr(aq, "_start_worker", lambda directory=None: starts.append(directory))

    result = aq.get_quota()
    assert result["status"] == "uninitialized"
    assert starts == [None]
    assert aq._is_fetching is True

    # While a fetch is already in flight, another poll does not spawn a second worker.
    aq.get_quota()
    assert starts == [None]

    # A cosmetic force click while idle spawns a fresh worker.
    aq._is_fetching = False
    aq.get_quota(force=True)
    assert starts == [None, None]


def test_worker_thread_end_to_end_uses_refresh(isolated, monkeypatch):
    starts = []
    monkeypatch.setattr(aq, "_start_worker", lambda directory=None: starts.append(directory))
    result = aq.get_quota(force=True)
    assert result["status"] == "uninitialized" and starts == [None]


def test_refresh_notifies_listeners_with_isolated_copies(isolated, monkeypatch):
    monkeypatch.setattr(aq, "_request_usage", lambda port, token, timeout=5.0: ("ok", _body()))
    _disc(isolated, 7101)
    received = []
    aq.register_listener(received.append)

    aq._refresh_now(isolated)

    assert len(received) == 1
    assert received[0]["status"] == "ok"
    received[0]["models"].clear()
    received[0]["credits"]["prompt"]["available"] = 0
    again = aq.get_quota()
    assert len(again["models"]) == 2
    assert again["credits"]["prompt"]["available"] == 500

    aq.unregister_listener(received.append)
    assert aq._listeners == []


def test_listener_errors_are_swallowed(isolated, monkeypatch):
    monkeypatch.setattr(aq, "_request_usage", lambda port, token, timeout=5.0: ("ok", _body()))
    _disc(isolated, 7102)

    def bad(_data):
        raise RuntimeError("listener bug")

    aq.register_listener(bad)
    result = aq._refresh_now(isolated)
    assert result["status"] == "ok"


def test_snapshot_is_a_copy(isolated, monkeypatch):
    monkeypatch.setattr(aq, "_request_usage", lambda port, token, timeout=5.0: ("ok", _body()))
    _disc(isolated, 8001)
    fetched = aq._refresh_now(isolated)
    fetched["models"].clear()
    fetched["credits"]["prompt"]["available"] = 0
    again = aq.get_quota()
    assert len(again["models"]) == 2
    assert again["credits"]["prompt"]["available"] == 500


def test_redirects_are_refused():
    opener = aq._get_opener()
    assert any(isinstance(h, aq._RefuseRedirectHandler) for h in opener.handlers)
    handler = aq._RefuseRedirectHandler()
    assert handler.redirect_request(None, None, 302, "Found", {}, "http://evil.example/") is None


def test_request_goes_to_loopback_with_csrf_header():
    req = aq._build_request(62302, TOKEN)
    assert req.full_url == f"http://127.0.0.1:62302{aq.USER_STATUS_PATH}"
    assert req.get_method() == "POST"
    assert req.get_header("X-codeium-csrf-token") == TOKEN
    assert req.data == b"{}"
    for bad_port in (0, -1, 65536):
        with pytest.raises(ValueError):
            aq._build_request(bad_port, TOKEN)


def test_http_401_is_mapped_without_exception_text(monkeypatch):
    class FakeOpener:
        def open(self, req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, f"Unauthorized Bearer {TOKEN}", None, None)

    monkeypatch.setattr(aq, "_get_opener", lambda: FakeOpener())
    kind, payload = aq._request_usage(62302, TOKEN)
    assert (kind, payload) == ("unauthorized", "http_401")
    assert TOKEN not in payload


def test_connection_refused_is_unreachable(monkeypatch):
    class FakeOpener:
        def open(self, req, timeout=None):
            raise urllib.error.URLError(f"refused {TOKEN}")

    monkeypatch.setattr(aq, "_get_opener", lambda: FakeOpener())
    assert aq._request_usage(62302, TOKEN) == ("error", "unreachable")


def test_oversized_response_is_rejected(monkeypatch):
    class FakeResp:
        status = 200

        def read(self, n=-1):
            return b"{" + b" " * aq.MAX_RESPONSE_BYTES + b"}"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeOpener:
        def open(self, req, timeout=None):
            return FakeResp()

    monkeypatch.setattr(aq, "_get_opener", lambda: FakeOpener())
    assert aq._request_usage(62302, TOKEN) == ("error", "oversized_response")


def test_token_never_in_result_or_logs(isolated, monkeypatch, caplog):
    class FakeOpener:
        def open(self, req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, f"Bearer {TOKEN}", None, None)

    monkeypatch.setattr(aq, "_get_opener", lambda: FakeOpener())
    _disc(isolated, 9001)
    caplog.set_level(logging.DEBUG)
    result = aq._refresh_now(isolated)
    assert result["status"] == "unauthorized"
    blob = repr(result) + json.dumps(result) + caplog.text + json.dumps(aq.get_quota())
    assert TOKEN not in blob


@pytest.mark.parametrize("delta,expected", [
    (2 * 3600 + 14 * 60 + 30, "resets in 2h 14m"),
    (3 * 86400 + 4 * 3600 + 59, "resets in 3d 4h"),
    (45 * 60, "resets in 45m"),
    (30, "resets in <1m"),
    (0, "resets now"),
    (-100, "resets now"),
])
def test_format_reset(delta, expected):
    now = 1_000_000.0
    assert aq.format_reset(now + delta, now=now) == expected


def test_format_reset_iso_and_garbage():
    now = 1_700_000_000.0
    iso = "2023-11-14T22:13:20Z"  # 1_700_000_000 epoch
    assert aq.format_reset(iso, now=now) == "resets now"
    assert aq.format_reset("2023-11-15T00:13:20Z", now=now).startswith("resets in 2h")
    assert aq.format_reset(None) == ""
    assert aq.format_reset("soon") == ""
    assert aq.format_reset(float("nan")) == ""


def test_debug_log_never_contains_token_when_request_errors(isolated, monkeypatch, caplog):
    monkeypatch.setattr(aq, "_request_usage", lambda *a, **k: ("error", "unreachable"))
    _disc(isolated, 9002)
    caplog.set_level(logging.DEBUG)
    aq._refresh_now(isolated)
    assert TOKEN not in caplog.text
