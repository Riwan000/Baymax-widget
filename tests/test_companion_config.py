"""Unit tests for companion.config and de-personalized companion modules."""

import json
from pathlib import Path
from unittest.mock import patch

from companion import config as user_config
from companion.brain import memory, persona
from companion.scanner import omni_profile, project_reader
from companion.telegram_bridge import config as tg_config


def test_user_name_precedence(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    monkeypatch.delenv("BAYMAX_USER_NAME", raising=False)

    # Profile fallback when no env or config.json
    assert user_config.get_user_name(profile={"name": "Ada Lovelace"}, config_path=cfg_file) == "Ada Lovelace"
    assert user_config.get_first_name(profile={"name": "Ada Lovelace"}, config_path=cfg_file) == "Ada"

    # config.json overrides profile
    cfg_file.write_text(json.dumps({"user_name": "Grace Hopper"}), encoding="utf-8")
    assert user_config.get_user_name(profile={"name": "Ada Lovelace"}, config_path=cfg_file) == "Grace Hopper"
    assert user_config.get_first_name(profile={"name": "Ada Lovelace"}, config_path=cfg_file) == "Grace"

    # Env var overrides config.json
    monkeypatch.setenv("BAYMAX_USER_NAME", "Alan Turing")
    assert user_config.get_user_name(profile={"name": "Ada Lovelace"}, config_path=cfg_file) == "Alan Turing"
    assert user_config.get_first_name(profile={"name": "Ada Lovelace"}, config_path=cfg_file) == "Alan"


def test_machine_name_precedence(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    monkeypatch.delenv("BAYMAX_MACHINE_NAME", raising=False)

    assert user_config.get_machine_name(profile={"hostname": "WORKSTATION-1"}, config_path=cfg_file) == "WORKSTATION-1"

    cfg_file.write_text(json.dumps({"machine_name": "Dev Box"}), encoding="utf-8")
    assert user_config.get_machine_name(profile={"hostname": "WORKSTATION-1"}, config_path=cfg_file) == "Dev Box"

    monkeypatch.setenv("BAYMAX_MACHINE_NAME", "ThinkPad")
    assert user_config.get_machine_name(profile={"hostname": "WORKSTATION-1"}, config_path=cfg_file) == "ThinkPad"


def test_workspace_roots_from_config_and_env(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    ws_a.mkdir()
    ws_b.mkdir()

    monkeypatch.delenv("BAYMAX_WORKSPACES", raising=False)

    # Dict format in config.json
    cfg_file.write_text(
        json.dumps({"workspaces": {"Main": str(ws_a), "Side": str(ws_b)}}),
        encoding="utf-8",
    )
    roots = user_config.get_workspace_roots(config_path=cfg_file)
    assert roots == {"Main": ws_a, "Side": ws_b}

    # List format in config.json
    cfg_file.write_text(json.dumps({"workspaces": [str(ws_a)]}), encoding="utf-8")
    roots = user_config.get_workspace_roots(config_path=cfg_file)
    assert roots == {"ws_a": ws_a}

    # Env var overrides config.json and supports both Label=Path and bare Path
    monkeypatch.setenv("BAYMAX_WORKSPACES", f"Work={ws_a};{ws_b}")
    roots = user_config.get_workspace_roots(config_path=cfg_file)
    assert roots == {"Work": ws_a, "ws_b": ws_b}


def test_telegram_save_config_preserves_other_keys(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "user_name": "Ada",
                "workspaces": {"Code": "C:/code"},
                "openrouter_api_key": "sk-or-example",
            }
        ),
        encoding="utf-8",
    )

    with patch.object(tg_config, "CONFIG_FILE", cfg_file):
        tg_config.save_config(bot_token="BOT_TOKEN", allowed_user_id=42)

    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["user_name"] == "Ada"
    assert saved["workspaces"] == {"Code": "C:/code"}
    assert saved["openrouter_api_key"] == "sk-or-example"
    assert saved["bot_token"] == "BOT_TOKEN"
    assert saved["allowed_user_id"] == 42


def test_persona_uses_dynamic_profile_without_hardcoded_identity(tmp_path, monkeypatch):
    import status_store

    temp_db = tmp_path / "profile.db"
    memory.init_db(db_path=temp_db)
    memory.set_profile_value("workspace_side_projects", "alpha, beta", db_path=temp_db)
    orig_get_full_profile = memory.get_full_profile
    monkeypatch.setattr(memory, "get_full_profile", lambda db_path=temp_db: orig_get_full_profile(db_path))
    monkeypatch.setattr(status_store, "get_sessions", lambda: [])
    monkeypatch.setenv("BAYMAX_USER_NAME", "Sam Rivera")
    monkeypatch.setenv("BAYMAX_MACHINE_NAME", "Studio-PC")

    prompt = persona.build_system_prompt()
    assert "Sam Rivera" in prompt
    assert "Studio-PC" in prompt
    assert "Workspace (Side Projects): alpha, beta" in prompt
    assert "Riwano" not in prompt
    assert "Lenovo Legion" not in prompt


def test_project_reader_resolves_configured_workspace(tmp_path, monkeypatch):
    ws = tmp_path / "my_code"
    proj = ws / "demo-app"
    proj.mkdir(parents=True)
    monkeypatch.setenv("BAYMAX_WORKSPACES", f"MyCode={ws}")

    assert project_reader.resolve_project_path("demo-app") == proj.resolve()
    assert project_reader.resolve_project_path("mycode") == ws.resolve()

    scanned = omni_profile.scan_all_workspaces()
    assert scanned == {"MyCode": ["demo-app"]}
