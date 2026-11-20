"""Configuration manager for Baymax Telegram Companion.

Stores bot token and authorized user ID locally in companion/data/config.json.
"""

import json
import os
from pathlib import Path

CONFIG_FILE = Path(__file__).resolve().parent.parent / "data" / "config.json"


def load_config():
    """Loads configuration from JSON file or environment variables."""
    cfg = {
        "bot_token": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        "allowed_user_id": int(os.environ.get("TELEGRAM_USER_ID", "0")) if os.environ.get("TELEGRAM_USER_ID") else None,
    }

    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if saved.get("bot_token"):
                cfg["bot_token"] = saved["bot_token"]
            if saved.get("allowed_user_id"):
                cfg["allowed_user_id"] = saved["allowed_user_id"]
        except Exception:
            pass

    return cfg


def save_config(bot_token=None, allowed_user_id=None):
    """Saves updated credentials to companion/data/config.json, preserving other keys."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            pass

    current = load_config()
    existing["bot_token"] = current["bot_token"]
    existing["allowed_user_id"] = current["allowed_user_id"]

    if bot_token is not None:
        existing["bot_token"] = bot_token.strip()
    if allowed_user_id is not None:
        existing["allowed_user_id"] = int(allowed_user_id)

    CONFIG_FILE.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    return existing
