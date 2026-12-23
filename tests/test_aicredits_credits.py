"""Tests for the AICredits wallet/spend tracker."""

import json

import aicredits_credits


def test_format_currency():
    assert aicredits_credits.format_currency(None) == "N/A"
    assert aicredits_credits.format_currency(1234.5) == "\u20b91,234.50"
    assert aicredits_credits.format_currency(0.0) == "\u20b90.00"
    assert aicredits_credits.format_currency(0.004) == "\u20b90.004"


def test_pick_walks_into_wrappers():
    assert aicredits_credits._pick({"data": {"balance_inr": 5}}, "balance_inr") == 5
    assert aicredits_credits._pick({"balance": 7}, "balance_inr", "balance") == 7
    assert aicredits_credits._pick({}, "balance_inr") is None


def test_rows_accepts_known_envelopes():
    assert aicredits_credits._rows({"logs": [1, 2]}, "logs", "requests") == [1, 2]
    assert aicredits_credits._rows({"data": {"items": [3]}}, "items") == [3]
    assert aicredits_credits._rows([4], "logs") == [4]


def test_get_api_key_prefers_management(monkeypatch, tmp_path):
    monkeypatch.setenv("AICREDITS_MANAGEMENT_KEY", "akm-abc")
    monkeypatch.setenv("AICREDITS_API_KEY", "sk-live-def")
    monkeypatch.setattr(aicredits_credits, "CONFIG_FILE", tmp_path / "missing.json")
    assert aicredits_credits.get_api_key() == ("akm-abc", "management")


def test_get_api_key_falls_back_to_inference(monkeypatch, tmp_path):
    monkeypatch.delenv("AICREDITS_MANAGEMENT_KEY", raising=False)
    monkeypatch.setenv("AICREDITS_API_KEY", "sk-live-def")
    monkeypatch.setattr(aicredits_credits, "CONFIG_FILE", tmp_path / "missing.json")
    assert aicredits_credits.get_api_key() == ("sk-live-def", "inference")


def test_get_api_key_from_config(monkeypatch, tmp_path):
    monkeypatch.delenv("AICREDITS_MANAGEMENT_KEY", raising=False)
    monkeypatch.delenv("AICREDITS_API_KEY", raising=False)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"aicredits_management_key": "akm-saved"}), encoding="utf-8")
    monkeypatch.setattr(aicredits_credits, "CONFIG_FILE", cfg)
    assert aicredits_credits.get_api_key() == ("akm-saved", "management")


def test_save_api_key_routes_by_prefix(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    monkeypatch.setattr(aicredits_credits, "CONFIG_FILE", cfg)
    aicredits_credits.save_api_key("akm-new")
    aicredits_credits.save_api_key("sk-live-new")
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["aicredits_management_key"] == "akm-new"
    assert data["aicredits_api_key"] == "sk-live-new"


def test_fetch_wallet_management(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "balance_inr": 250.0, "low_balance": False, "max_wallet_balance_inr": 5000,
    })
    wallet = aicredits_credits.fetch_wallet("akm-test")
    assert wallet["balance_inr"] == 250.0
    assert wallet["max_wallet_balance_inr"] == 5000


def test_fetch_wallet_inference_accepts_unknown_shape(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {"remaining": 42.5})
    assert aicredits_credits.fetch_wallet("sk-live-test")["balance_inr"] == 42.5


def test_fetch_usage_stats(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "total_requests": 1200,
        "total_cost_inr": 345.6,
        "total_tokens": 900000,
        "today": {"requests": 12, "cost_inr": 4.5, "tokens": 9000},
    })
    stats = aicredits_credits.fetch_usage_stats("akm-test")
    assert stats["requests"] == 1200
    assert stats["cost_inr"] == 345.6
    assert stats["requests_today"] == 12
    assert stats["cost_today_inr"] == 4.5


def test_fetch_cost_per_model_sorts_desc(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "models": [
            {"model": "cheap", "cost_inr": 1, "requests": 2},
            {"model": "pricey", "cost": 9, "request_count": 3},
        ],
    })
    rows = aicredits_credits.fetch_cost_per_model("akm-test")
    assert [r["model"] for r in rows] == ["pricey", "cheap"]
    assert rows[0]["requests"] == 3


def test_fetch_requests_parses_log(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "logs": [{
            "id": "req_1", "model": "openai/gpt-6-luna", "created_at": "2026-08-01T10:00:00Z",
            "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
            "cost_inr": 0.75, "state": "completed",
        }],
        "total": 1, "total_pages": 1,
    })
    log = aicredits_credits.fetch_requests("akm-test")
    assert log["total"] == 1
    assert log["requests"][0]["cost_inr"] == 0.75


def test_summarize_tiers(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "fetch_wallet", lambda key: {"balance_inr": 25.0})
    monkeypatch.setattr(aicredits_credits, "fetch_usage_stats", lambda key: {
        "requests": 3, "cost_inr": 1.0, "tokens": 10,
        "requests_today": 1, "cost_today_inr": 0.5,
    })
    data = aicredits_credits.summarize("akm-test", "management")
    assert data["status"] == "ok"
    assert data["tier"] == "critical"
    assert data["formatted"] == "\u20b925.00"
    assert data["spend_inr"] == 1.0


def test_summarize_without_usage_scope_is_partial(monkeypatch):
    def boom(key):
        raise RuntimeError("403 missing scope")

    monkeypatch.setattr(aicredits_credits, "fetch_wallet", lambda key: {"balance_inr": 500.0})
    monkeypatch.setattr(aicredits_credits, "fetch_usage_stats", boom)
    data = aicredits_credits.summarize("akm-test", "management")
    assert data["status"] == "partial"
    assert data["balance_inr"] == 500.0
    assert data["tier"] == "normal"


def test_summarize_inference_only(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "fetch_wallet", lambda key: {"balance_inr": 75.0})
    data = aicredits_credits.summarize("sk-live-test", "inference")
    assert data["status"] == "partial"
    assert data["spend_inr"] is None
    assert data["tier"] == "warn"

def test_fetch_usage_stats_live_flat_shape(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "cost_today": 3.93, "requests_today": 15, "tokens_today": 509374,
        "total_cost": 3.93, "total_requests": 15, "total_tokens": 509374,
    })
    stats = aicredits_credits.fetch_usage_stats("akm-test")
    assert stats["requests_today"] == 15
    assert stats["cost_today_inr"] == 3.93
    assert stats["tokens_today"] == 509374


def test_fetch_cost_per_model_live_shape(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "model_costs": [{"model": "deepseek/deepseek-v4.1-flash", "cost": 3.9389319353}],
    })
    rows = aicredits_credits.fetch_cost_per_model("akm-test")
    assert rows[0]["model"] == "deepseek/deepseek-v4.1-flash"
    assert abs(rows[0]["cost_inr"] - 3.9389319353) < 1e-9
    assert rows[0]["requests"] is None


def test_fetch_daily_live_shape(monkeypatch):
    monkeypatch.setattr(aicredits_credits, "_request", lambda path, key, params=None: {
        "daily_usage": [{"date": "2026-12-04", "cost": 3.93,
                         "models": [{"model": "m", "cost": 3.93}]}],
    })
    rows = aicredits_credits.fetch_daily("akm-test")
    assert rows == [{"date": "2026-12-04", "cost_inr": 3.93, "requests": None, "tokens": None}]