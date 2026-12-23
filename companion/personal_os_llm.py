"""Local Ollama drafting helpers for Personal OS v1.0.

Reuses companion.brain.llm so there is only one Ollama client in the repo.
Every helper falls back cleanly to a deterministic template when Ollama is
offline or returns malformed output — Personal OS must stay usable with zero
running models.
"""

import json
import re

from companion.brain import llm

TRIAGE_MODEL = "phi3:3.8b"
CONTRACT_MODEL = "qwen2.5-coder:7b"
REVIEW_MODEL = "llama3.1:8b"
DEFAULT_TIMEOUT = 45


def _call_ollama(prompt, system_prompt, preferred_model, num_predict=320, temperature=0.2):
    """Calls local Ollama if reachable, returning stripped text or None."""
    if not llm.is_ollama_available():
        return None
    model = llm.resolve_installed_model(preferred=preferred_model)
    if not model:
        return None
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]
    try:
        text, _ = llm.query_ollama_full(
            messages=messages,
            model=model,
            temperature=temperature,
            timeout=DEFAULT_TIMEOUT,
            num_predict=num_predict,
            think=False,
        )
    except Exception:
        return None
    cleaned = (text or "").strip()
    return cleaned or None


def _extract_json_object(text):
    if not text:
        return None
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def draft_idea_triage(title, problem="", active_projects=None):
    """Suggests value (1-5), problem summary, and suggested project for an idea."""
    active_list = ", ".join(active_projects or []) or "none"
    fallback = {
        "problem": (problem or "").strip() or "Needs clarification during Sunday review.",
        "estimated_value": 3,
        "suggested_project": "",
        "source": "fallback",
    }
    prompt = (
        f"Idea: {title}\n"
        f"Problem hint: {problem or 'not provided'}\n"
        f"Active projects: {active_list}\n\n"
        "Respond with JSON only: "
        '{"problem": "one short sentence", "estimated_value": 1-5, "suggested_project": "slug or empty"}'
    )
    raw = _call_ollama(
        prompt,
        "You triage new software ideas into an inbox. Keep answers brief and conservative.",
        preferred_model=TRIAGE_MODEL,
        num_predict=180,
    )
    parsed = _extract_json_object(raw)
    if not parsed:
        return fallback
    try:
        value = max(1, min(5, int(parsed.get("estimated_value", 3))))
    except Exception:
        value = 3
    return {
        "problem": str(parsed.get("problem") or fallback["problem"]).strip(),
        "estimated_value": value,
        "suggested_project": str(parsed.get("suggested_project") or "").strip().lower(),
        "source": "ollama",
    }


def draft_handoff(project_slug, notes):
    """Turns rough end-of-session notes into a structured handoff dict."""
    cleaned_notes = (notes or "").strip()
    fallback = {
        "what_i_was_doing": cleaned_notes or f"Working on {project_slug}",
        "what_changed": "",
        "current_state": "Paused at end of session",
        "blocker": "",
        "next_action": "Review STATE.md and continue from last change.",
        "relevant_files": "",
        "resume_cost": "low",
        "source": "fallback",
    }
    if not cleaned_notes:
        return fallback
    prompt = (
        f"Project: {project_slug}\nSession notes:\n{cleaned_notes}\n\n"
        "Respond with JSON only using keys: "
        "what_i_was_doing, what_changed, current_state, blocker, next_action, relevant_files, resume_cost (low|medium|high)."
    )
    raw = _call_ollama(
        prompt,
        "You write terse, accurate developer session handoffs.",
        preferred_model=TRIAGE_MODEL,
        num_predict=260,
    )
    parsed = _extract_json_object(raw)
    if not parsed:
        return fallback
    cost = str(parsed.get("resume_cost") or "low").strip().lower()
    if cost not in ("low", "medium", "high"):
        cost = "low"
    return {
        "what_i_was_doing": str(parsed.get("what_i_was_doing") or fallback["what_i_was_doing"]).strip(),
        "what_changed": str(parsed.get("what_changed") or "").strip(),
        "current_state": str(parsed.get("current_state") or fallback["current_state"]).strip(),
        "blocker": str(parsed.get("blocker") or "").strip(),
        "next_action": str(parsed.get("next_action") or fallback["next_action"]).strip(),
        "relevant_files": str(parsed.get("relevant_files") or "").strip(),
        "resume_cost": cost,
        "source": "ollama",
    }


def draft_task_contract(base_yaml, objective):
    """Optionally tightens acceptance criteria in a YAML contract via qwen2.5-coder."""
    prompt = (
        f"Objective: {objective}\n\n"
        f"Fill in concise acceptance_criteria in this YAML task contract without adding new scope:\n\n{base_yaml}\n\n"
        "Return YAML only."
    )
    raw = _call_ollama(
        prompt,
        "You generate strict, bounded YAML agent task contracts. Never invent extra features.",
        preferred_model=CONTRACT_MODEL,
        num_predict=420,
    )
    if not raw:
        return {"yaml": base_yaml, "source": "fallback"}
    # Strip markdown code fences if the model wrapped the YAML.
    cleaned = re.sub(r"^```(?:yaml|yml)?\s*", "", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned.strip())
    if "task:" not in cleaned:
        return {"yaml": base_yaml, "source": "fallback"}
    return {"yaml": cleaned.strip() + "\n", "source": "ollama"}


def draft_weekly_review(summary_text):
    """Drafts a concise weekly review markdown summary from outputs and parked items."""
    fallback = (
        "## Weekly Review (Draft)\n\n"
        + (summary_text.strip() or "No outputs recorded yet this week.")
        + "\n\n## Next Decisions\n- Confirm max 3 active projects.\n- Review due parked items (one enters, one leaves).\n"
    )
    if not (summary_text or "").strip():
        return {"markdown": fallback, "source": "fallback"}
    raw = _call_ollama(
        f"Summarize this week's Personal OS state in crisp markdown (Outputs, Bottlenecks, Parked Items Due, Next Focus):\n\n{summary_text}",
        "You are a concise engineering chief of staff writing a weekly review.",
        preferred_model=REVIEW_MODEL,
        num_predict=420,
        temperature=0.3,
    )
    if not raw:
        return {"markdown": fallback, "source": "fallback"}
    return {"markdown": raw.strip() + "\n", "source": "ollama"}
