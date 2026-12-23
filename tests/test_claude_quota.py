"""Tests for claude_quota: Claude subscription usage limits.

No real network: the opener is replaced with a fake, and the credentials file
lives in tmp_path via CLAUDE_CONFIG_DIR.
"""

import io
import json
import logging
import threading
import time
import urllib.error
import urllib.request

import pytest

import claude_quota

# Distinctive dummy so a leak anywhere is easy to grep for.
TOKEN = "dummy-oauth-value-MUST-NOT-LEAK-0123456789"
REFRESH = "dummy-refresh-value-MUST-NOT-LEAK"


class FakeResponse:
    def __init__(self, body):
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    """Records every request; `outcomes` are consumed in order, the last one
    repeats. An exception outcome is raised instead of returned."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append((req, timeout))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return FakeResponse(outcome)


def http_error(code):
    return urllib.error.HTTPError(
        claude_quota.USAGE_ENDPOINT, code, "err", {}, io.BytesIO(b"{}")
    )


GOOD_BODY = {
    "five_hour": {"utilization": 62.4, "resets_at": "2026-11-29T15:00:00.123456Z"},
    "seven_day": {"utilization": 31, "resets_at": "2026-12-02T09:00:00+00:00"},
    "seven_day_sonnet": {"utilization": 10.0, "resets_at": None},
    "seven_day_opus": None,
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Fresh cache, no API-key env, credentials under tmp_path, and a guard
    that fails the test if anything reaches the real urlopen."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(claude_quota, "_cached_result", {
        "status": "uninitialized",
        "plan": None,
        "limits": [],
        "formatted": "...",
        "tier": "normal",
        "error": None,
        "last_updated": 0,
    })
    monkeypatch.setattr(claude_quota, "_is_fetching", False)
    monkeypatch.setattr(claude_quota, "_listeners", [])

    def no_real_network(*args, **kwargs):
        raise AssertionError("real urlopen called")

    monkeypatch.setattr(urllib.request, "urlopen", no_real_network)
    return tmp_path


def write_creds(directory, token=TOKEN, plan="max", raw=None):
    path = directory / ".credentials.json"
    if raw is None:
        raw = json.dumps({
            "claudeAiOauth": {
                "accessToken": token,
                "refreshToken": REFRESH,
                "subscriptionType": plan,
            }
        })
    path.write_text(raw, encoding="utf-8")
    return path


def use_opener(monkeypatch, *outcomes):
    opener = FakeOpener(*outcomes)
    monkeypatch.setattr(claude_quota, "_get_opener", lambda: opener)
    return opener


def test_ok_parses_limits_formatted_and_plan(isolated, monkeypatch):
    write_creds(isolated)
    opener = use_opener(monkeypatch, GOOD_BODY)

    result = claude_quota._refresh_now()

    assert result["status"] == "ok"
    assert result["plan"] == "Max"
    assert result["error"] is None
    assert [row["key"] for row in result["limits"]] == ["five_hour", "seven_day", "seven_day_sonnet"]
    assert [row["label"] for row in result["limits"]] == ["5h", "7d", "7d Sonnet"]
    assert result["limits"][0]["used_percent"] == pytest.approx(62.4)
    assert isinstance(result["limits"][1]["used_percent"], float)
    assert result["limits"][0]["resets_at"] == pytest.approx(1795964400.123456)
    assert result["limits"][2]["resets_at"] is None
    assert result["formatted"] == "5h 62% · 7d 31%"
    assert result["tier"] == "normal"
    assert result["last_updated"] > 0
    assert claude_quota.get_quota()["status"] == "ok"
    assert len(opener.requests) == 1


def test_request_goes_to_anthropic_over_https_with_expected_headers(isolated, monkeypatch):
    write_creds(isolated)
    opener = use_opener(monkeypatch, GOOD_BODY)

    claude_quota._refresh_now()

    req, timeout = opener.requests[0]
    assert req.full_url == "https://api.anthropic.com/api/oauth/usage"
    assert req.get_method() == "GET"
    assert timeout == 5
    assert req.get_header("Authorization") == "Bearer " + TOKEN
    assert req.get_header("Anthropic-beta") == "oauth-2025-04-20"
    assert req.get_header("User-agent") == "ClaudeSessionsWidget/1.0"


@pytest.mark.parametrize("peak,tier", [
    (69.9, "normal"),
    (70.0, "warn"),
    (89.9, "warn"),
    (90.0, "critical"),
    (100, "critical"),
])
def test_tier_thresholds_use_max_of_all_limits(isolated, monkeypatch, peak, tier):
    write_creds(isolated)
    use_opener(monkeypatch, {
        "five_hour": {"utilization": 5, "resets_at": None},
        "seven_day": {"utilization": 5, "resets_at": None},
        "seven_day_opus": {"utilization": peak, "resets_at": None},
    })

    assert claude_quota._refresh_now()["tier"] == tier


@pytest.mark.parametrize("raw,expected", [
    ("pro", "Pro"), ("FREE", "Free"), ("team", "Team"), ("max", "Max"),
    ("enterprise", "Enterprise"), ("ultra", None), (None, None),
])
def test_plan_mapping(isolated, monkeypatch, raw, expected):
    write_creds(isolated, plan=raw)
    use_opener(monkeypatch, GOOD_BODY)

    assert claude_quota._refresh_now()["plan"] == expected


@pytest.mark.parametrize("var", ["ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"])
def test_api_key_mode_skips_request(isolated, monkeypatch, var):
    write_creds(isolated)
    monkeypatch.setenv(var, "something")
    opener = use_opener(monkeypatch, GOOD_BODY)

    result = claude_quota._refresh_now()

    assert result["status"] == "api_key_mode"
    assert result["limits"] == []
    assert result["plan"] is None
    assert opener.requests == []


def test_no_credentials_file(isolated, monkeypatch):
    opener = use_opener(monkeypatch, GOOD_BODY)

    result = claude_quota._refresh_now()

    assert result["status"] == "no_credentials"
    assert result["limits"] == []
    assert opener.requests == []


@pytest.mark.parametrize("raw", [
    "not json",
    json.dumps({"other": {}}),
    json.dumps({"claudeAiOauth": {"subscriptionType": "pro"}}),
    json.dumps({"claudeAiOauth": {"accessToken": ""}}),
    json.dumps({"claudeAiOauth": {"accessToken": 12345}}),
    json.dumps({"claudeAiOauth": {"accessToken": "abc\r\nX-Injected: 1"}}),
    json.dumps([1, 2]),
])
def test_unusable_credentials_are_no_credentials(isolated, monkeypatch, raw):
    write_creds(isolated, raw=raw)
    opener = use_opener(monkeypatch, GOOD_BODY)

    assert claude_quota._refresh_now()["status"] == "no_credentials"
    assert opener.requests == []


def test_credentials_file_is_not_modified(isolated, monkeypatch):
    path = write_creds(isolated)
    before = path.read_bytes()
    mtime = path.stat().st_mtime_ns
    use_opener(monkeypatch, GOOD_BODY)

    claude_quota._refresh_now()

    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == mtime
    assert [p.name for p in isolated.iterdir()] == [".credentials.json"]


@pytest.mark.parametrize("code", [401, 403])
def test_unauthorized(isolated, monkeypatch, code):
    write_creds(isolated, plan="pro")
    use_opener(monkeypatch, http_error(code))

    result = claude_quota._refresh_now()

    assert result["status"] == "unauthorized"
    assert result["error"] == "unauthorized"
    assert result["plan"] == "Pro"
    assert result["formatted"] == "Auth expired"


def test_token_is_reread_every_fetch(isolated, monkeypatch):
    write_creds(isolated, token="old-value")
    opener = use_opener(monkeypatch, http_error(401), GOOD_BODY)
    assert claude_quota._refresh_now()["status"] == "unauthorized"

    write_creds(isolated, token="new-value")
    assert claude_quota._refresh_now()["status"] == "ok"

    assert opener.requests[1][0].get_header("Authorization") == "Bearer new-value"


@pytest.mark.parametrize("failure,code", [
    (http_error(500), "provider_error"),
    (http_error(302), "provider_error"),
    (urllib.error.URLError("dns"), "network"),
    (TimeoutError("timed out"), "network"),
    (b"<html>not json</html>", "invalid_response"),
    (b"[1, 2, 3]", "invalid_response"),
    ({"five_hour": {"utilization": "lots"}}, "invalid_response"),
])
def test_errors_keep_previous_limits(isolated, monkeypatch, failure, code):
    write_creds(isolated)
    use_opener(monkeypatch, GOOD_BODY, failure)
    good = claude_quota._refresh_now()

    result = claude_quota._refresh_now()

    assert result["status"] == "error"
    assert result["error"] == code
    assert result["limits"] == good["limits"]
    assert result["formatted"] == good["formatted"]
    assert result["tier"] == good["tier"]


def test_rate_limited_is_its_own_state(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, http_error(429))

    result = claude_quota._refresh_now()

    assert result["status"] == "rate_limited"
    assert result["error"] == "rate_limited"
    assert result["limits"] == []
    assert result["formatted"] == "rate limited"


def test_rate_limit_keeps_previous_limits(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, GOOD_BODY, http_error(429))
    good = claude_quota._refresh_now()

    result = claude_quota._refresh_now()

    assert result["status"] == "rate_limited"
    assert result["limits"] == good["limits"]
    assert result["formatted"] == good["formatted"]


def test_rate_limit_backs_off_longer_than_normal_ttl(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, http_error(429))
    starts = []
    monkeypatch.setattr(claude_quota, "_start_worker", lambda: starts.append(1))
    claude_quota._refresh_now()

    claude_quota._cached_result["last_updated"] -= claude_quota.CACHE_TTL_SECONDS + 1
    claude_quota.get_quota()
    assert starts == []

    claude_quota._cached_result["last_updated"] -= (
        claude_quota.RATE_LIMIT_TTL_SECONDS - claude_quota.CACHE_TTL_SECONDS
    )
    claude_quota.get_quota()
    assert starts == [1]


def test_error_before_any_success_has_no_limits(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, http_error(500))

    result = claude_quota._refresh_now()

    assert result["status"] == "error"
    assert result["limits"] == []
    assert result["formatted"] == "Unavailable"


def test_oversized_response_is_invalid(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, b" " * (claude_quota.MAX_RESPONSE_BYTES + 10))

    assert claude_quota._refresh_now()["error"] == "invalid_response"


def test_malformed_rows_are_skipped(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, {
        "five_hour": {"utilization": 150, "resets_at": "2026-11-29T15:00:00Z"},
        "seven_day": {"utilization": 40, "resets_at": "garbage"},
        "seven_day_sonnet": {"utilization": True},
        "seven_day_opus": {"utilization": -1},
        "unknown_window": {"utilization": 99},
    })

    result = claude_quota._refresh_now()

    assert result["status"] == "ok"
    assert [row["key"] for row in result["limits"]] == ["seven_day"]
    assert result["limits"][0]["resets_at"] is None
    assert result["formatted"] == "7d 40%"


def test_nan_and_infinite_utilization_skipped(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, b'{"five_hour": {"utilization": NaN}, "seven_day": {"utilization": Infinity}}')

    assert claude_quota._refresh_now()["error"] == "invalid_response"


def test_token_never_in_result_listeners_or_logs(isolated, monkeypatch, caplog):
    write_creds(isolated)
    received = []
    claude_quota.register_listener(received.append)
    bearer = "Bearer " + TOKEN
    use_opener(
        monkeypatch,
        GOOD_BODY,
        http_error(401),
        http_error(500),
        urllib.error.URLError("boom " + bearer),
        ValueError("Invalid header value b'" + bearer + "'"),
        RuntimeError(TOKEN),
    )
    caplog.set_level(logging.DEBUG)

    results = [claude_quota._refresh_now() for _ in range(6)]
    results.append(claude_quota.get_quota())

    assert [r["error"] for r in results[:6]] == [
        None, "unauthorized", "provider_error", "network", "network", "network",
    ]
    for blob in [repr(r) for r in results] + [repr(r) for r in received]:
        assert TOKEN not in blob
        assert REFRESH not in blob
    assert TOKEN not in caplog.text
    assert len(received) == 6


def test_redirects_are_refused():
    handler = claude_quota._RefuseRedirectHandler()
    req = urllib.request.Request(claude_quota.USAGE_ENDPOINT, headers={"Authorization": "Bearer x"})

    assert handler.redirect_request(req, None, 302, "Found", {}, "https://elsewhere.example/") is None


def test_opener_uses_refusing_redirect_handler(monkeypatch):
    monkeypatch.setattr(claude_quota, "_opener", None)
    opener = claude_quota._get_opener()

    redirect_handlers = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
    assert redirect_handlers
    assert all(isinstance(h, claude_quota._RefuseRedirectHandler) for h in redirect_handlers)


@pytest.mark.parametrize("url", [
    "http://api.anthropic.com/api/oauth/usage",
    "https://api.anthropic.com.elsewhere.example/api/oauth/usage",
])
def test_non_anthropic_or_cleartext_endpoint_refused(isolated, monkeypatch, url):
    write_creds(isolated)
    monkeypatch.setattr(claude_quota, "USAGE_ENDPOINT", url)
    opener = use_opener(monkeypatch, GOOD_BODY)

    result = claude_quota._refresh_now()

    assert result["status"] == "error"
    assert result["error"] == "invalid_endpoint"
    assert opener.requests == []


def test_get_quota_uninitialized_spawns_refresh(monkeypatch):
    starts = []
    monkeypatch.setattr(claude_quota, "_start_worker", lambda: starts.append(1))

    result = claude_quota.get_quota()

    assert result["status"] == "uninitialized"
    assert result["formatted"] == "..."
    assert starts == [1]
    # While a fetch is in flight, further calls don't stack more workers.
    claude_quota.get_quota(force=True)
    assert starts == [1]


def test_ttl_caching(isolated, monkeypatch):
    write_creds(isolated)
    opener = use_opener(monkeypatch, GOOD_BODY)
    starts = []
    monkeypatch.setattr(claude_quota, "_start_worker", lambda: starts.append(1))
    claude_quota._refresh_now()

    assert claude_quota.get_quota()["status"] == "ok"
    assert starts == []
    assert len(opener.requests) == 1

    claude_quota._cached_result["last_updated"] -= claude_quota.CACHE_TTL_SECONDS + 1
    claude_quota.get_quota()
    assert starts == [1]


def test_force_bypasses_ttl(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, GOOD_BODY)
    starts = []
    monkeypatch.setattr(claude_quota, "_start_worker", lambda: starts.append(1))
    claude_quota._refresh_now()

    claude_quota.get_quota(force=True)

    assert starts == [1]


def test_worker_thread_end_to_end(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, GOOD_BODY)
    done = threading.Event()
    claude_quota.register_listener(lambda data: done.set())

    claude_quota.get_quota()

    assert done.wait(5)
    assert claude_quota.get_quota()["status"] == "ok"


def test_worker_crash_clears_fetching_flag(monkeypatch):
    def boom():
        raise RuntimeError("unexpected")

    monkeypatch.setattr(claude_quota, "_refresh_now", boom)
    claude_quota._is_fetching = True

    claude_quota._fetch_worker()

    assert claude_quota._is_fetching is False


def test_listener_copies_are_isolated_and_errors_swallowed(isolated, monkeypatch):
    write_creds(isolated)
    use_opener(monkeypatch, GOOD_BODY)

    def bad(data):
        data["limits"][0]["used_percent"] = 0
        raise RuntimeError("listener bug")

    claude_quota.register_listener(bad)
    claude_quota.register_listener(bad)  # duplicates ignored
    assert claude_quota._listeners == [bad]

    claude_quota._refresh_now()

    assert claude_quota.get_quota()["limits"][0]["used_percent"] == pytest.approx(62.4)
    claude_quota.unregister_listener(bad)
    assert claude_quota._listeners == []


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
    assert claude_quota.format_reset(now + delta, now=now) == expected


def test_format_reset_none_and_garbage():
    assert claude_quota.format_reset(None) == ""
    assert claude_quota.format_reset("soon", now=0) == ""
    assert claude_quota.format_reset(float("nan"), now=0) == ""


def test_format_reset_defaults_to_current_time():
    assert claude_quota.format_reset(time.time() + 3 * 3600 + 120).startswith("resets in 3h")
