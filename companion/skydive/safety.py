"""Two-tier safety gate and screen prompt-injection isolation for Skydive.

1. Untrusted Screen Isolation:
   All window titles, class names, and UIAutomation labels scraped from the
   desktop are sanitized and wrapped inside <untrusted_screen_elements> tags so
   visible webpage/document text cannot hijack the user's goal or switch modes.
2. Sink-Level Action Gate:
   - Guide mode hard-blocks all mouse/keyboard actuation at the sink.
   - Irreversible actions (destructive shell commands, Delete/Send/Pay/Submit
     buttons, system hotkeys, or model-flagged confirm=true) require explicit
     human confirmation and foreground HWND verification before running.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Dict, List, Optional

from companion.skydive.capture import ForegroundSnapshot, UIElement


UNTRUSTED_OPEN = "<untrusted_screen_elements>"
UNTRUSTED_CLOSE = "</untrusted_screen_elements>"

_DANGEROUS_TEXT_RE = re.compile(
    r"(?i)("
    r"\brm\s+-[rf]{1,2}\b|"
    r"\bdel\s+/[sqf]\b|"
    r"\bremove-item\b|"
    r"\bformat\s+[a-z]:|"
    r"\bshutdown\b|"
    r"\bgit\s+push\s+.*--force\b|"
    r"\bdrop\s+table\b|"
    r"\btruncate\s+table\b|"
    r"\bcurl\b[^|\n]*\|\s*(?:sh|bash|iex|pwsh)\b"
    r")"
)

_HIGH_STAKES_ELEMENT_RE = re.compile(
    r"(?i)\b(delete|remove|erase|uninstall|send|submit|pay|purchase|checkout|confirm|transfer|wipe)\b"
)

_CRITICAL_HOTKEYS = frozenset(
    {
        ("alt", "f4"),
        ("win", "r"),
        ("ctrl", "alt", "del"),
        ("ctrl", "alt", "delete"),
    }
)


@dataclass(frozen=True)
class RiskAssessment:
    """Result of evaluating one proposed action at the actuator sink."""

    allowed: bool
    requires_confirm: bool = False
    reason: str = ""


def _sanitize_untrusted_text(raw: str, max_len: int = 120) -> str:
    """Strips control chars and fake delimiter tags from scraped UI strings."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
    cleaned = re.sub(r"</?untrusted_screen_elements>", "", cleaned, flags=re.IGNORECASE)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1] + "…"
    return cleaned


def wrap_untrusted_screen_context(snapshot: ForegroundSnapshot) -> str:
    """Formats foreground window and indexed UI controls inside isolation tags."""
    title = _sanitize_untrusted_text(snapshot.title, 140)
    cls = _sanitize_untrusted_text(snapshot.class_name, 80)
    lines = [
        UNTRUSTED_OPEN,
        f"foreground_window: title={title!r} class={cls!r} cursor_norm={snapshot.cursor_norm}",
    ]
    for el in snapshot.elements:
        name = _sanitize_untrusted_text(el.name, 90)
        lines.append(
            f"#{el.element_id} [{el.role} {name!r}] @({el.x_norm}, {el.y_norm})"
        )
    lines.append(UNTRUSTED_CLOSE)
    return "\n".join(lines)


def assess_action_risk(
    action: Dict,
    mode: str,
    elements_by_id: Optional[Dict[int, UIElement]] = None,
) -> RiskAssessment:
    """Evaluates whether an action is blocked, safe, or requires user confirmation."""
    action_type = str(action.get("type") or "").strip().lower()
    if mode != "act":
        return RiskAssessment(
            allowed=False,
            requires_confirm=False,
            reason=f"Action {action_type!r} blocked in {mode!r} mode (annotations only).",
        )

    if bool(action.get("confirm", False)):
        return RiskAssessment(
            allowed=True,
            requires_confirm=True,
            reason="Model flagged action as high-stakes.",
        )

    if action_type == "type":
        text = str(action.get("text") or "")
        m = _DANGEROUS_TEXT_RE.search(text)
        if m:
            return RiskAssessment(
                allowed=True,
                requires_confirm=True,
                reason=f"Potentially destructive command/text detected ({m.group(0).strip()}).",
            )

    if action_type == "hotkey":
        keys = tuple(str(k).strip().lower() for k in (action.get("keys") or []))
        if keys in _CRITICAL_HOTKEYS:
            return RiskAssessment(
                allowed=True,
                requires_confirm=True,
                reason=f"System hotkey {'+'.join(keys)} requires confirmation.",
            )

    if action_type == "launch":
        target = str(action.get("target") or "").strip().lower()
        if any(bad in target for bad in ("powershell", "cmd.exe", "regedit", "diskpart", "format", ";", "|", "&")):
            return RiskAssessment(
                allowed=True,
                requires_confirm=True,
                reason=f"Launching {target!r} requires confirmation.",
            )
        return RiskAssessment(allowed=True, requires_confirm=False, reason="")

    if action_type == "close_window":
        return RiskAssessment(allowed=True, requires_confirm=False, reason="")

    if action_type in ("click", "double_click", "right_click"):
        el_id = action.get("element_id")
        if el_id is not None and elements_by_id and el_id in elements_by_id:
            el = elements_by_id[el_id]
            if _HIGH_STAKES_ELEMENT_RE.search(el.name):
                return RiskAssessment(
                    allowed=True,
                    requires_confirm=True,
                    reason=f"High-stakes control #{el_id} ({el.name!r}) requires confirmation.",
                )
        label_hint = str(action.get("label") or "")
        if label_hint and _HIGH_STAKES_ELEMENT_RE.search(label_hint):
            return RiskAssessment(
                allowed=True,
                requires_confirm=True,
                reason=f"High-stakes target ({label_hint!r}) requires confirmation.",
            )

    return RiskAssessment(allowed=True, requires_confirm=False, reason="")


def verify_target_hwnd(expected_hwnd: int, current_hwnd: int) -> bool:
    """Prevents TOCTOU focus-steal between confirmation prompt and execution."""
    if not expected_hwnd:
        return True
    return int(expected_hwnd) == int(current_hwnd)
