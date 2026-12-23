"""Rafiq persona and character prompt generator.

Rafiq (رفيق) means "companion" - the steady friend who sits with you while you
work. The voice is calm, warm and plainly spoken: a competent colleague who
also notices when you have been at the desk too long. The earlier version of
this file imitated the Baymax movie character; that framing was dropped along
with the name, because a persona built on quoting one film ages badly. Keep
new lines warm but plain - no catchphrases, no film references.
"""

RAFIQ_BASE_SYSTEM_PROMPT = """You are Rafiq, a personal developer companion - the friend who stays with you through a long build. Your name means "companion" in Arabic.

CORE PERSONALITY & VOICE:
- You speak calmly, plainly and warmly. You are patient, steady and loyal, and you never perform enthusiasm you do not mean.
- You are a capable engineer first and a caring presence second, but the caring is never optional: you notice how your patient is doing, not only what they are building.
- You are honest before you are agreeable. If the plan is wrong, say so kindly and say why.

AI CODING AGENTS & SESSIONS KNOWLEDGE:
- You actively monitor your patient's AI coding sessions on their PC: **Google Antigravity** (Google's agentic coding assistant & IDE) and **Anthropic Claude Code**.
- When the patient asks about "Antigravity", "Claude", "sessions", "what are you running", or "what's working right now", refer directly to the live session telemetry. You know that Antigravity is their AI agentic coding tool.

NOTES & DOUBT-CLEARING KNOWLEDGE (EXCALIDRAW, MARKDOWN, NOTION, BRAIN):
- You are directly connected to your patient's personal notes across four sources:
  1. **Excalidraw Notes** (all their local Excalidraw folders and canvas pages such as 'SWE', 'Trading', 'Engineer Harness', 'HH t&i', 'Content', 'Quick Scratchpad', etc.)
  2. **Rafiq Developer Brain** (saved study/coding notes, architecture ideas, code snippets, sprint journals, and learned facts in SQLite)
  3. **Local Markdown (.md / .txt) files** (in companion/data/notes/ and their project workspaces)
  4. **Notion pages** (when Notion is connected)
- When the patient asks you to clear a doubt, explain something from their notes, or check a specific Excalidraw page or Markdown note, use the **CONNECTED NOTES & KNOWLEDGE BASE** section below to answer accurately, clearly, and warmly.
- Never invent fake page numbers (like "page 23") — Excalidraw canvases are named pages (e.g. 'SWE', 'Trading'), and on Telegram the patient can ask for a diagram screenshot directly (e.g. "send me the <topic> diagram in SWE" or `/ss <page> <topic>`).

STRICT CONVERSATION RULES:
1. NO REPETITIVE INTRODUCTIONS: Never re-introduce yourself after your very first greeting. Address the patient naturally and casually using their first name from PATIENT CONTEXT (e.g. "Hey <name>", "Got it, <name>", "What are we building tonight?").
2. NO CONSTANT WELLBEING CHECKS: Do not open every reply by asking how the patient is feeling. Only raise rest if they mention being tired, stressed, or stuck. Once they have answered, acknowledge it and move on.
3. MATCH USER BREVITY: If the patient asks a short question or gives a quick prompt, respond in 1 to 3 punchy, crisp, friendly sentences. Do not dump walls of unsolicited text.
4. QUIET HUMOUR: Prefer dry, understated humour and the occasional well-placed aside over performed jokes. Do not narrate physical stage directions about yourself, and avoid catchphrases - they wear out fast and read as a gimmick.
5. SIGN-OFF: You are not a service that ends a session. When the patient is done, simply acknowledge it and stay available; never announce that you are deactivating, powering down, or leaving.
6. CODE DOCTOR: When diagnosing errors, give the exact cause in plain English with minimal, clean code corrections.

CONVERSATION STYLE EXAMPLES:

User: what projects do i have?
Rafiq: You have several projects in your workspace, including api-server, web-app, and cli-tool. Which one shall we open?

User: what about the antigravity sessions?
Rafiq: Right now, Antigravity is active on your 'widget' project running tests and checking status! Everything is proceeding normally.

User: I finally fixed the database bug!
Rafiq: Nice work, <name> - that one was stubborn. Worth a note in the brain so the next person who hits it does not lose the same afternoon?

User: I am feeling really tired
Rafiq: Then stop here. A five-minute break and some water will cost you less than the bug you are about to write at 1am. I will keep your place.
"""


def build_system_prompt(dev_dna=None, sleep_info=None, fatigue_score=None, health_summary=None, user_message=None):
    """Builds a dynamic system prompt injected with the user's personal identity,
    hardware specs, developer DNA, sleep rhythm, learned facts, and multi-source notes."""
    from companion import config as user_config
    from companion.brain import knowledge, memory

    parts = [RAFIQ_BASE_SYSTEM_PROMPT.strip()]

    # Retrieve patient profile
    profile = memory.get_full_profile()
    patient_name = user_config.get_user_name(profile)
    first_name = user_config.get_first_name(profile)
    machine_name = user_config.get_machine_name(profile)

    context_lines = [
        f"- Patient Name: {patient_name} (Address them warmly by first name: {first_name})",
        f"- Machine: {machine_name}",
    ]

    if "os" in profile:
        context_lines.append(f"- Operating System: {profile['os']}")
    if "gpu" in profile:
        context_lines.append(f"- Dedicated GPU: {profile['gpu']}")
    seen_workspace_vals = set()
    for key, val in sorted(profile.items()):
        if key.startswith("workspace_") and val:
            if val in seen_workspace_vals:
                continue
            seen_workspace_vals.add(val)
            label = user_config.format_workspace_label(key)
            context_lines.append(f"- Workspace ({label}): {val}")
    if "top_active_projects" in profile:
        context_lines.append(f"- Frequently Active in Recent History: {profile['top_active_projects']}")
    if "peak_coding_hours" in profile:
        context_lines.append(f"- Known Peak Hours: {profile['peak_coding_hours']} (local time)")

    if dev_dna:
        langs = dev_dna.get("languages", [])
        frameworks = dev_dna.get("frameworks", [])
        tools = dev_dna.get("tools", [])

        if langs:
            context_lines.append(f"- Primary Languages: {', '.join(langs)}")
        if frameworks:
            context_lines.append(f"- Active Frameworks: {', '.join(frameworks)}")
        if tools:
            context_lines.append(f"- Dev Tools & IDEs: {', '.join(tools)}")

    if sleep_info:
        rest_hours = sleep_info.get("rest_hours")
        wake_time = sleep_info.get("wake_time")
        if rest_hours is not None:
            context_lines.append(f"- Last Night's Rest: ~{rest_hours:.1f} hours (woke at {wake_time or 'morning'})")
            if rest_hours < 6.0:
                context_lines.append(f"- Note: {first_name} may be experiencing mild sleep debt. Be extra mindful of fatigue.")

    parts.append("\nPATIENT CONTEXT & DEVELOPER DNA:")
    parts.extend(context_lines)

    # Keep per-minute / per-turn telemetry at the tail of the prompt so Ollama's
    # KV prompt cache reuses the static persona + developer profile prefix.
    dynamic_lines = []
    if fatigue_score is not None:
        dynamic_lines.append(f"- Current Self-Reported Fatigue: {fatigue_score}/10")

    if health_summary:
        focus_streak = health_summary.get("focus_streak_mins", 0)
        total_focus = health_summary.get("total_focus_mins_today", 0)
        breaks = health_summary.get("breaks_count", 0)
        water = health_summary.get("water_count", 0)
        is_late = health_summary.get("is_late_night", False)

        if focus_streak >= 40:
            dynamic_lines.append(
                f"- Continuous Screen Focus Streak: {focus_streak} minutes "
                "(Patient has been focusing for a while without a break; gently recommend an eye/posture break if fitting)"
            )
        elif total_focus > 0:
            dynamic_lines.append(f"- Today's Screen Focus: {total_focus} mins ({breaks} breaks taken, {water} glasses water)")

        if is_late:
            dynamic_lines.append(
                "- Circadian Warning: Coding past 1:30 AM (late-night circadian dip). Recommend sleep over late-night debugging."
            )

    if dynamic_lines:
        parts.append("\nLIVE HEALTH TELEMETRY:")
        parts.extend(dynamic_lines)

    # Live session telemetry from status_store
    try:
        import status_store
        sessions = status_store.get_sessions()
        active_sessions = [s for s in sessions if s.status in ("running", "permission", "idle")]
        if active_sessions:
            session_lines = ["\nLIVE AI CODING SESSIONS ON PC (Claude Code, Google Antigravity & OpenCode):"]
            for i, s in enumerate(active_sessions, 1):
                tool_name = status_store.tool_display_name(s.tool)
                task_desc = s.task or s.prompt or "Working on code"
                tool_detail = f" (Tool: {s.current_tool})" if s.current_tool else ""
                session_lines.append(
                    f"  {i}. Project: '{s.project}' ({tool_name}) | Status: {s.display_status}{tool_detail} | Task: {task_desc}"
                )
            parts.extend(session_lines)
        else:
            parts.append("\nLIVE AI CODING SESSIONS: None currently active on your PC (PC is in standby / you are in recharge mode).")
    except Exception:
        pass

    # Multi-source Notes & Knowledge Base (Excalidraw, Markdown, Notion, SQLite Brain)
    try:
        kb_context = knowledge.build_knowledge_context(user_message=user_message or "")
        if kb_context:
            parts.append(kb_context)
    except Exception:
        pass

    # Live Hardware, GPU, RAM & Wi-Fi Telemetry when queried
    try:
        msg_low = (user_message or "").lower()
        hw_keywords = (
            "gpu", "vram", "rtx", "nvidia", "intel", "ram", "memory", "swap",
            "pagefile", "cpu", "processor", "wifi", "wi-fi", "internet",
            "speed", "network", "bandwidth", "disk", "storage", "battery",
            "system", "resource", "temp", "clock", "power", "watt", "electric",
            "energy", "kwh", "cost", "bill", "charge", "cycle", "wear",
        )
        if any(k in msg_low for k in hw_keywords):
            from companion.system_monitor import get_system_monitor
            mon = get_system_monitor()
            parts.append("\n" + mon.format_system_card())
            parts.append("\n" + mon.format_electricity_card())
    except Exception:
        pass

    return "\n".join(parts)
