"""LangGraph state machine for Rafiq: the personal developer companion.

Coordinates triage, Code Doctor diagnosis, health checks, and the
deactivation protocol ('I am satisfied with my care').
"""

import re
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from companion.brain import llm, memory, persona
from companion.health.sensor import health_manager


class RafiqState(TypedDict):
    user_message: str
    task_type: str  # 'chat' | 'code' | 'health' | 'deactivate'
    error_context: Optional[str]
    fatigue_score: Optional[int]
    satisfaction_status: str  # 'unsatisfied' | 'awaiting_confirmation' | 'satisfied'
    response: str
    deactivated: bool
    history: Optional[List[Dict[str, str]]]


def is_satisfaction_phrase(text: str) -> bool:
    """Checks if the user stated the movie deactivation phrase."""
    pattern = r"\b(i\s+am\s+)?satisfied\s+with\s+(my\s+)?care\b"
    return bool(re.search(pattern, text.lower()))


def triage_node(state: RafiqState) -> Dict[str, Any]:
    """Triages user input into code diagnosis, health evaluation, or deactivation."""
    msg = state.get("user_message", "").strip()

    # Check for movie deactivation protocol
    if is_satisfaction_phrase(msg):
        return {
            "task_type": "deactivate",
            "satisfaction_status": "satisfied",
            "deactivated": True,
            "response": (
                "Right then - I will be here when you need me. "
                "I am glad you are satisfied with your care. "
                "Returning to charging station to recharge. Goodbye! 💤"
            ),
        }

    # Detect 1-10 fatigue rating response (e.g. '3', '3/10', 'fatigue is 4')
    rating_match = re.search(r"\b([1-9]|10)\b", msg)
    if rating_match and len(msg.split()) <= 5:
        score = int(rating_match.group(1))
        memory.log_health_vitals(fatigue_score=score)
        return {"task_type": "health", "fatigue_score": score, "deactivated": False}

    # Detect code errors / stack traces
    has_traceback = any(
        kw in msg.lower() or kw in (state.get("error_context") or "").lower()
        for kw in ["traceback", "error:", "exception:", "syntaxerror", "importerror", "typeerror", "failed test"]
    )

    if state.get("error_context") or has_traceback:
        return {"task_type": "code", "deactivated": False}

    # Detect health keywords
    health_keywords = ["tired", "fatigue", "pain", "eyes", "headache", "posture", "water", "sleep", "stress"]
    if any(kw in msg.lower() for kw in health_keywords):
        return {"task_type": "health", "deactivated": False}

    return {"task_type": "chat", "deactivated": False}


def code_doctor_node(state: RafiqState) -> Dict[str, Any]:
    """Diagnoses code errors, stack traces, and test failures using the reasoning model."""
    dna = memory.get_dev_dna_profile()
    health_summary = health_manager.get_health_summary()
    sys_prompt = persona.build_system_prompt(
        dev_dna=dna,
        health_summary=health_summary,
        user_message=state.get("user_message", ""),
    )
    sys_prompt += (
        "\n\nROLE OVERRIDE (CODE DOCTOR):\n"
        "You are diagnosing a code issue for your patient. "
        "1. Identify the root cause directly and calmly.\n"
        "2. Suggest the exact, minimal correction without unnecessary fluff.\n"
        "3. Conclude with a calm reassurance."
    )

    # Track frustration / consecutive errors
    spike_warning = health_manager.frustration.record_error()

    prompt = state.get("user_message", "")
    if state.get("error_context"):
        prompt = f"Error Context:\n```\n{state['error_context']}\n```\n\nPatient Query: {prompt}"

    raw_response = llm.query_rafiq(
        system_prompt=sys_prompt,
        user_prompt=prompt,
        conversation_history=state.get("history"),
        task_type="code",
    )

    # Clean up DeepSeek reasoning tags if present
    cleaned = re.sub(r"<think>.*?</think>", "", raw_response, flags=re.DOTALL).strip()
    if spike_warning:
        cleaned = f"{cleaned}\n\n{spike_warning}"

    return {"response": cleaned}


def health_node(state: RafiqState) -> Dict[str, Any]:
    """Provides gentle ergonomic, eye-care, and fatigue advice."""
    score = state.get("fatigue_score")
    sleep_info = memory.get_latest_sleep()
    health_summary = health_manager.get_health_summary()
    sys_prompt = persona.build_system_prompt(
        sleep_info=sleep_info,
        fatigue_score=score,
        health_summary=health_summary,
        user_message=state.get("user_message", ""),
    )

    if score is not None:
        sys_prompt += (
            f"\n\nROLE OVERRIDE (HEALTH EVALUATION):\n"
            f"The patient just gave you their fatigue score: {score} out of 10.\n"
            f"CRITICAL: DO NOT ASK FOR THEIR FATIGUE RATING AGAIN.\n"
            f"Directly evaluate the score of {score}/10:\n"
            f"- If 1 to 4: State that {score}/10 indicates a healthy, focused flow state. Praise them and ask what they would like to code or work on today.\n"
            f"- If 5 to 7: Note moderate strain and gently prescribe a 5-minute break, a glass of water, and rolling their shoulders.\n"
            f"- If 8 to 10: Advise stepping away from the screen for 15-20 minutes.\n"
            f"Keep your tone warm and supportive."
        )
    else:
        sys_prompt += (
            "\n\nROLE OVERRIDE (HEALTHCARE CHECK):\n"
            "Address the user's fatigue, posture, or physical strain with calm medical care."
        )

    reply = llm.query_rafiq(
        system_prompt=sys_prompt,
        user_prompt=state.get("user_message", ""),
        conversation_history=state.get("history"),
        task_type="health",
    )
    return {"response": reply}


def conversational_node(state: RafiqState) -> Dict[str, Any]:
    """General conversation in Rafiq's authentic movie persona."""
    dna = memory.get_dev_dna_profile()
    sleep_info = memory.get_latest_sleep()
    health_summary = health_manager.get_health_summary()
    sys_prompt = persona.build_system_prompt(
        dev_dna=dna,
        sleep_info=sleep_info,
        fatigue_score=state.get("fatigue_score"),
        health_summary=health_summary,
        user_message=state.get("user_message", ""),
    )

    reply = llm.query_rafiq(
        system_prompt=sys_prompt,
        user_prompt=state.get("user_message", ""),
        conversation_history=state.get("history"),
        task_type="chat",
    )
    return {"response": reply}


def route_after_triage(state: RafiqState) -> str:
    """Conditional router based on triage outcome."""
    if state.get("deactivated"):
        return END

    task = state.get("task_type", "chat")
    if task == "code":
        return "code_doctor_node"
    elif task == "health":
        return "health_node"
    return "conversational_node"


def build_rafiq_graph():
    """Compiles and returns the LangGraph state machine for Rafiq."""
    builder = StateGraph(RafiqState)

    builder.add_node("triage_node", triage_node)
    builder.add_node("code_doctor_node", code_doctor_node)
    builder.add_node("health_node", health_node)
    builder.add_node("conversational_node", conversational_node)

    builder.add_edge(START, "triage_node")
    builder.add_conditional_edges(
        "triage_node",
        route_after_triage,
        {
            "code_doctor_node": "code_doctor_node",
            "health_node": "health_node",
            "conversational_node": "conversational_node",
            END: END,
        },
    )

    builder.add_edge("code_doctor_node", END)
    builder.add_edge("health_node", END)
    builder.add_edge("conversational_node", END)

    return builder.compile()


# Singleton compiled graph instance
rafiq_graph = build_rafiq_graph()
