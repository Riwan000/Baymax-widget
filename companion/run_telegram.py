"""Entry point to launch Baymax Telegram Companion daemon.

Run from PowerShell:
    .venv\\Scripts\\python.exe companion\\run_telegram.py
"""

import asyncio
import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from companion.telegram_bridge import config, pairing
from companion.telegram_bridge.bot import create_telegram_app
from companion.telegram_bridge.watcher import SessionWatcher


def prompt_for_token():
    """Friendly wizard to configure Telegram bot token if not set."""
    print("\n" + "=" * 65)
    print("  BAYMAX TELEGRAM COMPANION — FIRST-TIME SETUP")
    print("=" * 65)
    print("To connect Baymax to your phone via Telegram:")
    print("1. Open Telegram on your phone or desktop.")
    print("2. Search for '@BotFather' and message him: /newbot")
    print("3. Give your bot a name (e.g. 'My Baymax Companion') and username.")
    print("4. BotFather will give you an API Token (e.g. 7123456789:AAH...)")
    print("-" * 65)

    token = input("Paste your Bot Token here: ").strip()
    if token:
        config.save_config(bot_token=token)
        print("\n[Token saved successfully to companion/data/config.json!]")
        return token
    else:
        print("\n[Setup cancelled: Token is required to start the Telegram bot.]")
        sys.exit(1)


async def main_async(token, allowed_user_id):
    app = create_telegram_app(token)

    # Initialize bot
    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    bot_info = await app.bot.get_me()
    print("\n" + "=" * 65)
    print(f"  BAYMAX TELEGRAM BOT IS ONLINE: @{bot_info.username}")
    print(f"  Local Brain: Ollama (llama3.1:8b)")
    print(f"  Session Watcher: Monitoring ~/.claude/widget-status/")
    if allowed_user_id:
        print(f"  Security: Locked to Telegram User ID: {allowed_user_id}")
    else:
        pairing.ensure_code()
        print("  Security: NOT PAIRED - the bot answers no one until you pair.")
        print(f"  Open {pairing.PAIRING_FILE} and send its /start <code> line")
        print(f"  to the bot from your phone (single use, expires in {pairing.PAIRING_TTL_SECONDS // 60} min).")
    print("=" * 65 + "\n")

    # Start session watcher task if target user is known
    watcher_task = None
    if allowed_user_id:
        watcher = SessionWatcher(bot=app.bot, target_chat_id=allowed_user_id)
        watcher_task = asyncio.create_task(watcher.run_loop())
        print(f"[Live Session Push Alerts: ACTIVE for Chat ID {allowed_user_id}]")

    print("Listening for messages & session events... (Press Ctrl+C to stop)\n")

    try:
        # Keep alive
        while True:
            # If pairing (/start <code>) just bound a user, start the watcher dynamically
            if watcher_task is None:
                updated_cfg = config.load_config()
                new_id = updated_cfg.get("allowed_user_id")
                if new_id:
                    allowed_user_id = new_id
                    watcher = SessionWatcher(bot=app.bot, target_chat_id=allowed_user_id)
                    watcher_task = asyncio.create_task(watcher.run_loop())
                    print(f"\n[Bound to User ID {allowed_user_id}! Live Session Push Alerts ACTIVE]")

            await asyncio.sleep(2)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nStopping Baymax Telegram daemon...")
    finally:
        if watcher_task:
            watcher_task.cancel()
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        print("Baymax Telegram daemon stopped. Goodbye! 💤")


def main():
    cfg = config.load_config()
    token = cfg.get("bot_token")

    if not token:
        token = prompt_for_token()

    allowed_user_id = cfg.get("allowed_user_id")

    try:
        asyncio.run(main_async(token, allowed_user_id))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
