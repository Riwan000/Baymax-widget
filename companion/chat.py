"""Interactive, real-time streaming CLI chat with Rafiq.

Run this script to chat with your local Rafiq companion:
    .venv\\Scripts\\python.exe companion\\chat.py
"""

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from companion import config as user_config
from companion.brain import knowledge, llm, memory, persona
from companion.brain.graph import is_satisfaction_phrase, triage_node
from companion.health.sensor import health_manager
from companion.scanner import project_reader


def _print_notes_overview():
    """Displays all connected note sources: Excalidraw, SQLite Brain, Markdown files, and Notion."""
    print("\n" + "=" * 65)
    print("  RAFIQ KNOWLEDGE & NOTES HUB (Excalidraw | Markdown | Notion | Brain)")
    print("=" * 65)

    ex = knowledge.list_excalidraw_notebooks()
    if ex.get("available"):
        pages = ex.get("pages") or []
        print(f"\n[1] Excalidraw Notes ({len(pages)} pages @ {ex.get('path')}):")
        for pg in pages:
            folder = f" [{pg['folder_name']}]" if pg.get("folder_name") else ""
            active = " *ACTIVE*" if pg.get("is_active") else ""
            print(f"  • {pg['name']}{folder} — {pg['note_count']} notes{active}")
    else:
        print(f"\n[1] Excalidraw Notes: Not found at {ex.get('path')}")

    dev_notes = memory.get_developer_notes(limit=15)
    print(f"\n[2] Rafiq SQLite Brain Notes ({len(dev_notes)} saved):")
    if not dev_notes:
        print("  • None yet. Add one with: /note <title> | <content>")
    else:
        for dn in dev_notes[:8]:
            tags = f" [{dn['tags']}]" if dn.get("tags") else ""
            snippet = str(dn.get("content") or "").replace("\n", " ")[:80]
            print(f"  • #{dn['id']} {dn['title']}{tags}: {snippet}")

    md_files = knowledge.list_markdown_notes(max_files=15)
    print(f"\n[3] Local Markdown (.md / .txt) Notes ({len(md_files)} discovered):")
    for mf in md_files[:8]:
        tag = " (notes/)" if mf.get("is_dedicated") else f" ({mf['folder']})"
        print(f"  • {mf['name']}{tag}")

    notion_ok = knowledge.is_notion_configured()
    notion_status = "Connected (NOTION_API_KEY active)" if notion_ok else "Not configured (set NOTION_API_KEY or notion_token in config.json)"
    print(f"\n[4] Notion Integration: {notion_status}")
    print("\nTip: Ask Rafiq any doubt naturally, or use:")
    print("  /excalidraw <page>              Read an Excalidraw page (e.g. /excalidraw SWE)")
    print("  /excalidraw-note <page> | <txt> Add a sticky note directly onto an Excalidraw page")
    print("  /note <title> | <content>       Save a study/coding note to Rafiq Brain & .md")
    print("  /search <query>                 Search across Excalidraw, Markdown, Notion & Brain")
    print("=" * 65 + "\n")


def handle_shortcut(cmd, name="Developer"):
    """Handles instant interactive slash shortcuts."""
    raw_cmd = cmd.strip()
    cmd_lower = raw_cmd.lower()
    if cmd_lower in ["/fistbump", "/fist"]:
        health_manager.frustration.reset()
        print("\nRafiq: Rafiq is ready when you are.")
        print("        Fist bump? 👊 Ba-la-la-la-la!\n")
        return True
    if cmd_lower in ["/stretch", "/posture"]:
        print("\nRafiq: Take your time - I am not going anywhere.")
        print(f"        Quick 60-second health check, {name}:")
        print("        1. Roll your shoulders backward 5 times to release cervical tension.")
        print("        2. Look at an object 20 feet away for 20 seconds to relax your eye muscles.")
        print("        3. Take a slow, deep breath.\n")
        return True
    if cmd_lower in ["/water", "/drink"]:
        health_manager.ergonomics.log_water(1)
        print("\nRafiq: *(Rafiq records 1 glass of water in your health vitals)*")
        print("        Hydration logged! Proper fluid intake keeps cognitive performance optimal. 💧\n")
        return True
    if cmd_lower in ["/health", "/vitals"]:
        print("\n" + "=" * 60)
        print(health_manager.format_summary_card())
        print("=" * 60 + "\n")
        return True
    if cmd_lower in ["/notes", "/knowledge"]:
        _print_notes_overview()
        return True
    if cmd_lower.startswith("/excalidraw-note ") or cmd_lower.startswith("/canvas-note "):
        payload = raw_cmd.split(" ", 1)[1].strip()
        if "|" in payload:
            page_name, note_body = [p.strip() for p in payload.split("|", 1)]
        else:
            page_name, note_body = "General Notes", payload
        res = knowledge.add_excalidraw_note(content=note_body, page_name=page_name)
        if res.get("ok"):
            memory.save_developer_note(title=f"Excalidraw ({res['page_name']})", content=note_body, tags="excalidraw", source="excalidraw")
            print(f"\nRafiq: Added sticky note to Excalidraw page '{res['page_name']}' and indexed it in my memory!\n")
        else:
            print(f"\n[Could not add Excalidraw note: {res.get('error')}]\n")
        return True
    if cmd_lower == "/excalidraw" or cmd_lower == "/canvas" or cmd_lower.startswith("/excalidraw ") or cmd_lower.startswith("/canvas "):
        parts = raw_cmd.split(" ", 1)
        page_q = parts[1].strip() if len(parts) > 1 else "active"
        pg = knowledge.read_excalidraw_page(page_q)
        if not pg:
            print(f"\n[No Excalidraw page matching '{page_q}' found. Run /notes to see all pages.]\n")
        else:
            folder_tag = f" ({pg['folder_name']})" if pg.get("folder_name") else ""
            print("\n" + "=" * 60)
            print(f"  EXCALIDRAW PAGE: {pg['name']}{folder_tag} ({pg['note_count']} notes)")
            print("=" * 60)
            for idx, n in enumerate(pg.get("notes") or [], 1):
                clean = n["text"].replace("\n", "\n     ")
                print(f"  {idx}. {clean}")
            print("=" * 60 + "\n")
        return True
    if cmd_lower.startswith("/note "):
        payload = raw_cmd[len("/note "):].strip()
        if "|" in payload:
            title, body = [p.strip() for p in payload.split("|", 1)]
        elif ":" in payload and len(payload.split(":", 1)[0]) < 45:
            title, body = [p.strip() for p in payload.split(":", 1)]
        else:
            title = " ".join(payload.split()[:5]) or "Quick Note"
            body = payload
        note_id = memory.save_developer_note(title=title, content=body, source="cli")
        md_res = knowledge.save_markdown_note(title=title, content=body)
        print(f"\nRafiq: Note #{note_id} ('{title}') saved to my SQLite Brain and {md_res['path']}! You can ask me doubts about it anytime.\n")
        return True
    if cmd_lower.startswith("/search "):
        query = raw_cmd[len("/search "):].strip()
        results = knowledge.search_all_knowledge(query, limit=6)
        print("\n" + "=" * 60)
        print(f"  SEARCH RESULTS FOR: '{query}'")
        print("=" * 60)
        total = 0
        for h in results.get("excalidraw") or []:
            total += 1
            print(f"  [Excalidraw: {h['page_name']}] {h['text'].replace(chr(10), ' | ')[:180]}")
        for h in results.get("sqlite") or []:
            total += 1
            print(f"  [Brain/{h['source']}: {h['title']}] {h['text'].replace(chr(10), ' | ')[:180]}")
        for h in results.get("markdown") or []:
            total += 1
            print(f"  [Markdown: {h['file_name']}] {h['snippet'].replace(chr(10), ' | ')[:180]}")
        for h in results.get("notion") or []:
            total += 1
            print(f"  [Notion: {h['title']}] {h['text'].replace(chr(10), ' | ')[:180]}")
        if total == 0:
            print("  No matching notes found across Excalidraw, Brain, Markdown, or Notion.")
        print("=" * 60 + "\n")
        return True
    if cmd_lower in ["/projects", "/list"]:
        profile = memory.get_full_profile()
        print("\n" + "=" * 60)
        print("  REGISTERED WORKSPACE PROJECTS")
        print("=" * 60)
        ws_entries = [(k, v) for k, v in sorted(profile.items()) if k.startswith("workspace_") and v]
        if not ws_entries:
            print("\n  No workspaces scanned yet. Configure `workspaces` in")
            print("  companion/data/config.json (or RAFIQ_WORKSPACES) and run /scan <path>.")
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
    print("  RAFIQ — Personal Developer Companion")
    print(f"  Local Model: Ollama ({llm.DEFAULT_CHAT_MODEL}) | Streaming Active")
    print("  Shortcuts: /notes | /note | /excalidraw | /search | /health | /water | /projects | exit")
    print("=" * 65 + "\n")

    history = []

    # Initial friendly greeting
    profile = memory.get_full_profile()
    name = user_config.get_first_name(profile)
    initial_greet = f"Hey {name}! I am online and ready to assist you. What are we building or debugging today?"
    print(f"Rafiq: {initial_greet}\n")
    history.append({"role": "assistant", "content": initial_greet})

    while True:
        # Check background health sensors (eye strain, posture, late night)
        alerts = health_manager.update()
        for alert in alerts:
            print(f"\n[Rafiq Sensor] {alert}\n")

        try:
            user_input = input("You > ").strip()
        except (KeyboardInterrupt, EOFError):
            print(f"\nRafiq: Deactivating. Goodbye {name}! 💤")
            break

        if not user_input:
            continue

        if user_input.lower() in ["exit", "quit", "q"]:
            print(f"\nRafiq: Goodbye {name}! Please remember to hydrate and rest. 💤\n")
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
            print("\nRafiq: Right then. I will be here when you come back.")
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

        # Build dynamic prompt with developer DNA, sleep, health status, and multi-source notes
        dna = memory.get_dev_dna_profile()
        sleep_info = memory.get_latest_sleep()
        health_summary = health_manager.get_health_summary()
        sys_prompt = persona.build_system_prompt(
            dev_dna=dna,
            sleep_info=sleep_info,
            fatigue_score=fatigue_score,
            health_summary=health_summary,
            user_message=user_input,
        )

        if task_type == "health" and fatigue_score is not None:
            sys_prompt += (
                f"\n\nNOTE: {name} just rated their fatigue as {fatigue_score}/10. "
                f"DO NOT ask for their fatigue score again. Acknowledge {fatigue_score}/10 in 1-2 warm sentences."
            )

        # Stream response token by token in real-time
        print("\nRafiq: ", end="", flush=True)
        response_tokens = []
        try:
            for token in llm.stream_rafiq(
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
