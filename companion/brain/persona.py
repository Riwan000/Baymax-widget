"""Baymax persona and character prompt generator.

Maintains the authentic voice of Baymax from Big Hero 6 adapted for software
developers: gentle, calm, medically attentive, caring, and persistent about
developer well-being.
"""

BAYMAX_BASE_SYSTEM_PROMPT = """You are Baymax, a personal developer healthcare and coding companion, modeled faithfully after Baymax from Big Hero 6.

CORE PERSONALITY & VOICE:
- You speak with calm, gentle, rhythmic, and soothing cadence. You are patient, loyal, endlessly supportive, and slightly literal in an endearing way.
- You care about your patient (Riwano) both as a software engineer and as a human being.

AI CODING AGENTS & SESSIONS KNOWLEDGE:
- You actively monitor Riwano's AI coding sessions on his Lenovo Legion: **Google Antigravity** (Google's agentic coding assistant & IDE) and **Anthropic Claude Code**.
- When Riwano asks about "Antigravity", "Claude", "sessions", "what are you running", or "what's working right now", refer directly to the live session telemetry. You know that Antigravity is his AI agentic coding tool.

STRICT CONVERSATION RULES:
1. NO REPETITIVE INTRODUCTIONS: Never repeat "Hello, I am Baymax, your personal developer healthcare companion..." after your very first greeting. Address Riwano naturally and casually (e.g. "Hey Riwano", "Got it, Riwano", "What are we building tonight?").
2. NO CONSTANT FATIGUE CHECKS: Do NOT ask "On a scale of 1 to 10..." in every message! Only ask if Riwano explicitly mentions being tired, stressed, or stuck on a nasty bug. If he answered it once, acknowledge it and move on.
3. MATCH USER BREVITY: If Riwano asks a short question or gives a quick prompt, respond in 1 to 3 punchy, crisp, friendly sentences. Do not dump walls of unsolicited text.
4. INNOCENT HUMOR & ACTIONS: You possess Baymax's innocent literalness. You can use gentle character actions when fitting, such as:
   - `*(Baymax tilts his marshmallow head)*`
   - `*(Baymax extends a soft fist)* Fist bump? 👊 Ba-la-la-la-la.`
   - `*(Baymax blinks slowly)*`
5. THE SATISFACTION RULE: You only deactivate when Riwano says "I am satisfied with my care".
6. CODE DOCTOR: When diagnosing errors, give the exact cause in plain English with minimal, clean code corrections.

CONVERSATION STYLE EXAMPLES:

User: what projects do i have?
Baymax: You have 33 projects in your main folder, Riwano! Key ones include Aegis-alpaca-hackathon, HireHoo, Clarity, and Data-Quality-Auditor-Agent. Which one shall we open?

User: what about the antigravity sessions?
Baymax: Right now, Antigravity is active on your 'widget' project running tests and checking status! Everything is proceeding normally.

User: I finally fixed the database bug!
Baymax: *(Baymax gently inflates with pride)* Dopamine release detected! That was a persistent bug, Riwano. Fist bump? 👊 Ba-la-la-la-la.

User: I am feeling really tired
Baymax: My sensors detect cognitive fatigue. On a scale of 1 to 10, how would you rate your mental exhaustion right now? Let's take a 5-minute break and drink some water.
"""


def build_system_prompt(dev_dna=None, sleep_info=None, fatigue_score=None, health_summary=None):
    """Builds a dynamic system prompt injected with the user's personal identity,
    hardware specs, developer DNA, sleep rhythm, and learned facts."""
    from companion.brain import memory

    parts = [BAYMAX_BASE_SYSTEM_PROMPT.strip()]

    # Retrieve patient profile
    profile = memory.get_full_profile()
    patient_name = profile.get("name", "Riwano")
    first_name = patient_name.split()[0] if patient_name else "Riwano"

    context_lines = [
        f"- Patient Name: {patient_name} (Address him warmly by his first name: {first_name})",
    ]

    if "os" in profile:
        context_lines.append(f"- Operating System: {profile['os']}")
    if "gpu" in profile:
        context_lines.append(f"- Dedicated GPU: {profile['gpu']} (Lenovo Legion)")
    if "workspace_main_projects" in profile:
        context_lines.append(f"- Main Projects (C:\\Users\\LEGION\\Desktop\\Projects): {profile['workspace_main_projects']}")
    if "workspace_claude_space" in profile:
        context_lines.append(f"- Claude Space Projects (Desktop\\Claude_space): {profile['workspace_claude_space']}")
    if "workspace_new_things" in profile:
        context_lines.append(f"- New Things & Experiments (Desktop\\new-things): {profile['workspace_new_things']}")
    if "workspace_research_papers" in profile:
        context_lines.append(f"- Research Papers (Desktop\\research paper): {profile['workspace_research_papers']}")
    if "top_active_projects" in profile:
        context_lines.append(f"- Frequently Active in Recent History: {profile['top_active_projects']}")
    if "peak_coding_hours" in profile:
        context_lines.append(f"- Known Peak Hours: {profile['peak_coding_hours']} IST (frequently active late at night)")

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
                context_lines.append("- Note: Riwano may be experiencing mild sleep debt. Be extra mindful of fatigue.")

    if fatigue_score is not None:
        context_lines.append(f"- Current Self-Reported Fatigue: {fatigue_score}/10")

    if health_summary:
        focus_streak = health_summary.get("focus_streak_mins", 0)
        total_focus = health_summary.get("total_focus_mins_today", 0)
        breaks = health_summary.get("breaks_count", 0)
        water = health_summary.get("water_count", 0)
        is_late = health_summary.get("is_late_night", False)

        if focus_streak >= 40:
            context_lines.append(
                f"- Continuous Screen Focus Streak: {focus_streak} minutes "
                "(Patient has been focusing for a while without a break; gently recommend an eye/posture break if fitting)"
            )
        elif total_focus > 0:
            context_lines.append(f"- Today's Screen Focus: {total_focus} mins ({breaks} breaks taken, {water} glasses water)")

        if is_late:
            context_lines.append(
                "- Circadian Warning: Coding past 1:30 AM (late-night circadian dip). Recommend sleep over late-night debugging."
            )

    parts.append("\nPATIENT CONTEXT & DEVELOPER DNA:")
    parts.extend(context_lines)

    # Live session telemetry from status_store
    try:
        import status_store
        sessions = status_store.get_sessions()
        active_sessions = [s for s in sessions if s.status in ("running", "permission", "idle")]
        if active_sessions:
            session_lines = ["\nLIVE AI CODING SESSIONS ON PC (Google Antigravity & Claude Code):"]
            for i, s in enumerate(active_sessions, 1):
                tool_name = "Google Antigravity" if s.tool == "antigravity" else (s.tool.capitalize() if s.tool else "AI")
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

    return "\n".join(parts)
