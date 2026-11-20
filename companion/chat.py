"""Interactive, real-time streaming CLI chat with Baymax.

Run this script to chat with your local Baymax companion:
    .venv\\Scripts\\python.exe companion\\chat.py
"""

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from companion import config as user_config
from companion.brain import llm, memory, persona
from companion.brain.graph import is_satisfaction_phrase, triage_node
from companion.health.sensor import health_manager
from companion.scanner import project_reader


def handle_shortcut(cmd, name="Developer"):
    """Handles instant interactive slash shortcuts."""
    cmd = cmd.lower().strip()
    if cmd in ["/fistbump", "/fist"]:
        health_manager.frustration.reset()
        print("\nBaymax: *(Baymax gently waddles forward and extends a soft marshmallow fist)*")
        print("        Fist bump? 👊 Ba-la-la-la-la!\n")
        return True
    if cmd in ["/stretch", "/posture"]:
        print("\nBaymax: *(Baymax blinks slowly and rolls his marshmallow shoulders)*")
        print(f"        Quick 60-second health check, {name}:")
        print("        1. Roll your shoulders backward 5 times to release cervical tension.")
        print("        2. Look at an object 20 feet away for 20 seconds to relax your eye muscles.")
        print("        3. Take a slow, deep breath.\n")
        return True
    if cmd in ["/water", "/drink"]:
        health_manager.ergonomics.log_water(1)
        print("\nBaymax: *(Baymax records 1 glass of water in your health vitals)*")
        print("        Hydration logged! Proper fluid intake keeps cognitive performance optimal. 💧\n")
        return True
    if cmd in ["/health", "/vitals"]:
        print("\n" + "=" * 60)
        print(health_manager.format_summary_card())
        print("=" * 60 + "\n")
        return True
    if cmd in ["/projects", "/list"]:
        profile = memory.get_full_profile()
        print("\n" + "=" * 60)
        print("  REGISTERED WORKSPACE PROJECTS")
        print("=" * 60)
        ws_entries = [(k, v) for k, v in sorted(profile.items()) if k.startswith("workspace_") and v]
        if not ws_entries:
            print("\n  No workspaces scanned yet. Configure `workspaces` in")
            print("  companion/data/config.json (or BAYMAX_WORKSPACES) and run /scan <path>.")
        else:
            for key, val in ws_entries:
                label = user_config.format_workspace_label(key)
                print(f"\n[{label}]")
                for i, p in enumerate(val.split(", "), 1):
                    print(f"  {i}. {p}")
        print("=" * 60 + "\n")
        return True
    return False


def main():
    print("\n" + "=" * 65)
    print("  BAYMAX — Personal Developer Healthcare & Coding Companion")
    print(f"  Local Model: Ollama ({llm.DEFAULT_CHAT_MODEL}) | Streaming Active")
    print("  Shortcuts: /health | /water | /stretch | /fistbump | /projects | exit")
    print("=" * 65 + "\n")

    history = []

    # Initial friendly greeting
    profile = memory.get_full_profile()
    name = user_config.get_first_name(profile)
    initial_greet = f"Hey {name}! I am online and ready to assist you. What are we building or debugging today?"
    print(f"Baymax: {initial_greet}\n")
    history.append({"role": "assistant", "content": initial_greet})

    while True:
        # Check background health sensors (eye strain, posture, late night)
        alerts = health_manager.update()
        for alert in alerts:
            print(f"\n[Baymax Sensor] {alert}\n")

        try:
            user_input = input("You > ").strip()
        except (KeyboardInterrupt, EOFError):
            print(f"\nBaymax: Deactivating. Goodbye {name}! 💤")
            break

        if not user_input:
            continue

        if user_input.lower() in ["exit", "quit", "q"]:
            print(f"\nBaymax: Goodbye {name}! Please remember to hydrate and rest. 💤\n")
            break

        if user_input.lower() in ["/clear", "clear"]:
            history = []
            print("\n[Conversation memory reset]\n")
            continue

        # Handle instant shortcuts
        if handle_shortcut(user_input, name=name):
            continue

        # Check for movie deactivation
        if is_satisfaction_phrase(user_input):
            print("\nBaymax: It has been a pleasure being your personal developer healthcare companion.")
            print("        I am glad you are satisfied with your care. Returning to charging station. Goodbye! 💤\n")
            break

        # Handle project scanning command
        scan_match = re.match(r"^(?:/scan|scan|read|analyze)\s+(.+)$", user_input, re.IGNORECASE)
        if scan_match:
            raw_target = scan_match.group(1).strip()
            print(f"\n[Scanning: '{raw_target}'...]")
            scan_res = project_reader.read_project(raw_target)
            if "error" not in scan_res:
                if scan_res.get("is_root"):
                    items = scan_res.get("items", [])
                    user_input = (
                        f"I just scanned my '{scan_res['name']}' workspace ({scan_res['path']}). "
                        f"It contains {len(items)} items: {', '.join(items)}. "
                        f"Give me a clear, clean 2-sentence summary of what's inside."
                    )
                    print(f"[Workspace '{scan_res['name']}' ({len(items)} items) registered!]")
                else:
                    user_input = (
                        f"I scanned my project '{scan_res['name']}'. "
                        f"Tech stack: {', '.join(scan_res['languages'] + scan_res['frameworks']) or 'Standard'}. "
                        f"Key folders: {', '.join(scan_res['layout']['folders'])}. "
                        f"Give me a brief, friendly overview of what you learned."
                    )
                    print(f"[Project '{scan_res['name']}' registered in memory!]")
            else:
                print(f"[{scan_res['error']}]")

        # Triage state
        state_in = {
            "user_message": user_input,
            "task_type": "chat",
            "error_context": None,
            "fatigue_score": None,
            "satisfaction_status": "unsatisfied",
            "response": "",
            "deactivated": False,
            "history": history,
        }
        triage_out = triage_node(state_in)
        task_type = triage_out.get("task_type", "chat")
        fatigue_score = triage_out.get("fatigue_score")

        # Build dynamic prompt with developer DNA, sleep, and health status
        dna = memory.get_dev_dna_profile()
        sleep_info = memory.get_latest_sleep()
        health_summary = health_manager.get_health_summary()
        sys_prompt = persona.build_system_prompt(
            dev_dna=dna,
            sleep_info=sleep_info,
            fatigue_score=fatigue_score,
            health_summary=health_summary,
        )

        if task_type == "health" and fatigue_score is not None:
            sys_prompt += (
                f"\n\nNOTE: {name} just rated their fatigue as {fatigue_score}/10. "
                f"DO NOT ask for their fatigue score again. Acknowledge {fatigue_score}/10 in 1-2 warm sentences."
            )

        # Stream response token by token in real-time
        print("\nBaymax: ", end="", flush=True)
        response_tokens = []
        try:
            for token in llm.stream_baymax(
                system_prompt=sys_prompt,
                user_prompt=user_input,
                conversation_history=history[-8:],
                task_type=task_type,
                temperature=0.7,
            ):
                sys.stdout.write(token)
                sys.stdout.flush()
                response_tokens.append(token)
            print("\n")
        except Exception as e:
            print(f"\n[Connection error with local Ollama: {e}]\n")
            continue

        full_reply = "".join(response_tokens).strip()

        # Update multi-turn history
        history.append({"role": "user", "content": user_input})
        history.append({"role": "assistant", "content": full_reply})

        # Save to memory vault
        memory.save_prompt_turn(prompt_text=user_input)


if __name__ == "__main__":
    main()
