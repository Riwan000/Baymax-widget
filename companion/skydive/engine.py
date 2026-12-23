"""Asynchronous Skydive co-pilot engine with mid-flight steering & safety gates.

Coordinates FrameRingBuffer, VisionLLMClient, safety.py, and Win32Actuator.
Runs planning/actuation on a background worker thread and emits thread-safe
callbacks for the Qt overlay, floating command bar, and Rafiq avatar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from companion.skydive.actuator import (
    ActuatorBackend,
    OverrideWatchdog,
    Win32Actuator,
)
from companion.skydive.capture import (
    FrameRingBuffer,
    ForegroundSnapshot,
    ScreenGeometry,
    UIElement,
    compute_frame_diff,
    get_active_monitor_geometry,
    get_foreground_snapshot,
)
from companion.skydive.safety import (
    assess_action_risk,
    verify_target_hwnd,
    wrap_untrusted_screen_context,
)
from companion.skydive.vision_llm import VisionLLMClient


_DIRECT_LAUNCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(excalidraw|claude|obsidian|chrome|notepad|calculator|calc|settings|explorer|terminal|vscode)\s*$",
    re.IGNORECASE,
)
_DIRECT_CLOSE_RE = re.compile(
    r"^\s*(?:please\s+)?close\s+(?:the\s+)?([a-z0-9 ._-]{2,40})\s*$",
    re.IGNORECASE,
)
_AUTO_ACT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start|click|press|type|scroll|close|switch\s+to|go\s+to|run|search\s+for)\b",
    re.IGNORECASE,
)


class SkydiveMode(str, Enum):
    GUIDE = "guide"
    ACT = "act"


class SpeedTier(str, Enum):
    DEFAULT = "default"
    FASTEST = "fastest"


class SkydiveState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    AWAITING_CONFIRM = "awaiting_confirm"
    PAUSED_BY_USER = "paused_by_user"
    DONE = "done"
    STOPPED = "stopped"
    ERROR = "error"


@dataclass
class PendingConfirmation:
    """Action paused at the sink awaiting human Approve / Cancel."""

    action: Dict[str, Any]
    reason: str
    target_hwnd: int
    elements_by_id: Dict[int, UIElement]
    geometry: ScreenGeometry
    generation_id: int


@dataclass
class SkydiveStatusEvent:
    """Snapshot pushed to UI listeners whenever engine state or step changes."""

    state: SkydiveState
    mode: SkydiveMode
    speed_tier: SpeedTier
    message: str = ""
    annotations: List[Dict[str, Any]] = field(default_factory=list)
    cursor_norm: Optional[tuple] = None
    pending_confirm: Optional[PendingConfirmation] = None


class SkydiveEngine:
    """Orchestrates real-time perception, planning, steering, and safe actuation."""

    def __init__(
        self,
        vlm: Optional[VisionLLMClient] = None,
        ring_buffer: Optional[FrameRingBuffer] = None,
        actuator: Optional[ActuatorBackend] = None,
        snapshot_fn: Optional[Callable[[ScreenGeometry], ForegroundSnapshot]] = None,
        on_status: Optional[Callable[[SkydiveStatusEvent], None]] = None,
        max_turns: int = 12,
        enable_watchdog: bool = True,
    ):
        self.vlm = vlm or VisionLLMClient()
        self.ring_buffer = ring_buffer or FrameRingBuffer()
        self.actuator = actuator or Win32Actuator()
        self._default_snapshot = snapshot_fn is None
        self._snapshot_fn = snapshot_fn or (lambda g: get_foreground_snapshot(geometry=g))
        self._on_status = on_status
        self.max_turns = max_turns
        self._enable_watchdog = enable_watchdog

        self._lock = threading.RLock()
        self.mode = SkydiveMode.GUIDE
        self.speed_tier = SpeedTier.DEFAULT
        self.state = SkydiveState.IDLE
        self._generation_id = 0
        self._goal = ""
        self._target_hwnd = 0
        self._steering_notes: List[str] = []
        self._history: List[str] = []
        self._pending_confirm: Optional[PendingConfirmation] = None
        self._confirm_event = threading.Event()
        self._confirm_approved = False
        self._worker: Optional[threading.Thread] = None
        self._watchdog: Optional[OverrideWatchdog] = None

    def set_on_status(self, cb: Callable[[SkydiveStatusEvent], None]) -> None:
        self._on_status = cb

    def set_mode(self, mode: SkydiveMode) -> None:
        with self._lock:
            self.mode = mode
            if self._watchdog is not None:
                self._watchdog.set_armed(mode == SkydiveMode.ACT)

    def set_speed_tier(self, tier: SpeedTier) -> None:
        with self._lock:
            self.speed_tier = tier

    def start_task(
        self,
        goal: str,
        mode: Optional[SkydiveMode] = None,
        speed_tier: Optional[SpeedTier] = None,
        target_hwnd: int = 0,
    ) -> int:
        """Starts a new Skydive task in the background; returns its generation_id."""
        goal = (goal or "").strip()
        if not goal:
            return self._generation_id

        with self._lock:
            self._generation_id += 1
            gen = self._generation_id
            if mode is not None:
                self.mode = mode
            elif self.mode == SkydiveMode.GUIDE and _AUTO_ACT_RE.match(goal):
                self.mode = SkydiveMode.ACT
            if speed_tier is not None:
                self.speed_tier = speed_tier
            self._goal = goal
            self._target_hwnd = int(target_hwnd or 0)
            self._steering_notes.clear()
            self._history.clear()
            self._pending_confirm = None
            self._confirm_approved = False
            self._confirm_event.set()
            self.state = SkydiveState.RUNNING

        self._emit(SkydiveState.RUNNING, f"Starting: {goal}")
        self._start_watchdog()
        self._worker = threading.Thread(
            target=self._run_loop, args=(gen,), daemon=True, name="SkydiveEngineWorker"
        )
        self._worker.start()
        return gen

    def resume(self) -> int:
        """Resumes a PAUSED_BY_USER session from the current screen."""
        with self._lock:
            if self.state != SkydiveState.PAUSED_BY_USER or not self._goal:
                return self._generation_id
            self._generation_id += 1
            gen = self._generation_id
            self._pending_confirm = None
            self._confirm_approved = False
            self._confirm_event.set()
            self.state = SkydiveState.RUNNING
            goal = self._goal

        if isinstance(self.actuator, Win32Actuator):
            self.actuator.last_agent_pos = self.actuator.get_cursor_pos()
            self.actuator.last_synth_at = time.monotonic()

        self._emit(SkydiveState.RUNNING, f"Resuming: {goal}")
        self._start_watchdog()
        self._worker = threading.Thread(
            target=self._run_loop, args=(gen,), daemon=True, name="SkydiveEngineWorker"
        )
        self._worker.start()
        return gen

    def steer(self, note: str) -> int:
        """Injects a mid-flight correction; increments generation_id to preempt batch."""
        note = (note or "").strip()
        if not note:
            return self._generation_id
        with self._lock:
            self._generation_id += 1
            gen = self._generation_id
            self._steering_notes.append(note)
            if self.state == SkydiveState.AWAITING_CONFIRM:
                self._confirm_approved = False
                self._confirm_event.set()
            self._emit(self.state, f"Steering: {note}")
            return gen

    def resolve_confirmation(self, approved: bool) -> None:
        """Called by the UI when the user clicks Approve or Cancel."""
        with self._lock:
            self._confirm_approved = bool(approved)
            self._confirm_event.set()

    def stop(self, reason: str = "Stopped by user", state: SkydiveState = SkydiveState.STOPPED) -> None:
        """Immediately aborts queued actions and halts the active session."""
        with self._lock:
            self._generation_id += 1
            self._pending_confirm = None
            self._confirm_approved = False
            self._confirm_event.set()
            self.state = state
        if self._watchdog is not None:
            self._watchdog.stop()
        self._emit(state, reason, annotations=[])

    def _start_watchdog(self) -> None:
        if not self._enable_watchdog or not isinstance(self.actuator, Win32Actuator):
            return
        if self._watchdog is not None:
            self._watchdog.stop()
        self._watchdog = OverrideWatchdog(
            self.actuator,
            on_mouse_takeover=lambda: self.stop(
                "Paused — physical mouse moved", SkydiveState.PAUSED_BY_USER
            ),
            on_kill_switch=lambda: self.stop(
                "Aborted (Esc × 2)", SkydiveState.STOPPED
            ),
        )
        self._watchdog.start(armed=(self.mode == SkydiveMode.ACT))

    def _emit(
        self,
        state: SkydiveState,
        message: str = "",
        annotations: Optional[List[Dict[str, Any]]] = None,
        cursor_norm: Optional[tuple] = None,
        pending_confirm: Optional[PendingConfirmation] = None,
    ) -> None:
        cb = self._on_status
        if cb is None:
            return
        try:
            cb(
                SkydiveStatusEvent(
                    state=state,
                    mode=self.mode,
                    speed_tier=self.speed_tier,
                    message=message,
                    annotations=list(annotations or []),
                    cursor_norm=cursor_norm,
                    pending_confirm=pending_confirm,
                )
            )
        except Exception:
            pass

    def _is_stale(self, gen: int) -> bool:
        with self._lock:
            return self._generation_id != gen or self.state in (
                SkydiveState.STOPPED,
                SkydiveState.PAUSED_BY_USER,
                SkydiveState.ERROR,
            )

    def _resolve_xy(
        self,
        action: Dict[str, Any],
        elements_by_id: Dict[int, UIElement],
        geom: ScreenGeometry,
    ) -> tuple:
        el_id = action.get("element_id")
        if el_id is not None and el_id in elements_by_id:
            el = elements_by_id[el_id]
            xn, yn = el.x_norm, el.y_norm
        else:
            xn = float(action.get("x", 500))
            yn = float(action.get("y", 500))
        px, py = geom.norm_to_screen(xn, yn)
        return (int(round(xn)), int(round(yn))), (px, py)

    def _execute_single_action(
        self,
        action: Dict[str, Any],
        elements_by_id: Dict[int, UIElement],
        geom: ScreenGeometry,
    ) -> None:
        atype = str(action.get("type") or "").lower()
        if atype == "wait":
            time.sleep(min(2.0, max(0.05, float(action.get("seconds", 0.3)))))
            return
        if atype == "type":
            self.actuator.type_text(str(action.get("text") or ""))
            return
        if atype == "hotkey":
            keys = [str(k) for k in (action.get("keys") or [])]
            self.actuator.hotkey(keys)
            return
        if atype == "launch":
            self.actuator.launch(str(action.get("target") or ""))
            return
        if atype == "close_window":
            self.actuator.close_window(str(action.get("target") or ""))
            return

        _, (px, py) = self._resolve_xy(action, elements_by_id, geom)
        if atype == "click":
            self.actuator.click(px, py, button="left", clicks=1)
        elif atype == "double_click":
            self.actuator.click(px, py, button="left", clicks=2)
        elif atype == "right_click":
            self.actuator.click(px, py, button="right", clicks=1)
        elif atype == "scroll":
            delta = int(action.get("delta_y", -120))
            self.actuator.scroll(px, py, delta)

    def _run_loop(self, start_gen: int) -> None:
        prev_thumb = None
        last_steering_count = 0
        try:
            with self._lock:
                init_goal = self._goal
                init_mode = self.mode
            m_launch = _DIRECT_LAUNCH_RE.match(init_goal)
            if m_launch and init_mode == SkydiveMode.ACT:
                target = m_launch.group(1).strip()
                launch_action = {"type": "launch", "target": target}
                risk = assess_action_risk(launch_action, init_mode.value, {})
                if risk.allowed and not risk.requires_confirm:
                    ann = [{"kind": "callout", "x": 500, "y": 460, "label": f"Opening {target}…"}]
                    self._emit(
                        SkydiveState.RUNNING,
                        f"Opening {target}…",
                        annotations=ann,
                        cursor_norm=(500, 500),
                    )
                    self.actuator.launch(target)
                    self._finish(
                        SkydiveState.DONE,
                        f"Opened {target}.",
                        annotations=ann,
                        cursor_norm=(500, 500),
                    )
                    return

            m_close = _DIRECT_CLOSE_RE.match(init_goal)
            if m_close and init_mode == SkydiveMode.ACT:
                target = m_close.group(1).strip()
                ann = [{"kind": "callout", "x": 950, "y": 40, "label": f"Closing {target}…"}]
                self._emit(
                    SkydiveState.RUNNING,
                    f"Closing {target}…",
                    annotations=ann,
                    cursor_norm=(950, 25),
                )
                closed = self.actuator.close_window(target)
                self._finish(
                    SkydiveState.DONE if closed else SkydiveState.ERROR,
                    f"Closed {target}." if closed else f"Could not find window matching {target!r}.",
                    annotations=ann if closed else [],
                    cursor_norm=(950, 25) if closed else None,
                )
                return

            for turn in range(self.max_turns):
                with self._lock:
                    active_gen = self._generation_id
                    if self.state in (
                        SkydiveState.STOPPED,
                        SkydiveState.PAUSED_BY_USER,
                        SkydiveState.ERROR,
                    ):
                        return
                    goal = self._goal
                    mode = self.mode
                    tier = self.speed_tier
                    steering = list(self._steering_notes)

                has_new_steering = len(steering) > last_steering_count
                last_steering_count = len(steering)

                # Idle-gating: skip redundant VLM call if screen didn't change and no new steering
                if turn > 0 and not has_new_steering:
                    changed, frame = self.ring_buffer.has_changed_since(prev_thumb)
                    if not changed and frame is not None:
                        frame = self.ring_buffer.wait_for_settle(
                            timeout_ms=450,
                            cancel_check=lambda: self._is_stale(active_gen),
                        )
                else:
                    frame = self.ring_buffer.capture_now()

                if frame is None:
                    self._finish(SkydiveState.ERROR, "Desktop capture unavailable.")
                    return

                prev_thumb = frame.thumb_luma
                with self._lock:
                    pref_hwnd = self._target_hwnd
                geom = frame.geometry or get_active_monitor_geometry(pref_hwnd)
                if self._default_snapshot:
                    snapshot = get_foreground_snapshot(geometry=geom, preferred_hwnd=pref_hwnd)
                else:
                    snapshot = self._snapshot_fn(geom)
                elements_by_id = {el.element_id: el for el in snapshot.elements}
                screen_ctx = wrap_untrusted_screen_context(snapshot)

                plan = self.vlm.plan_step(
                    goal=goal,
                    mode=mode.value,
                    speed_tier=tier.value,
                    screen_context=screen_ctx,
                    jpeg_bytes=frame.jpeg_bytes,
                    steering_notes=steering,
                    history_summary=self._history,
                )

                # If user steered while VLM was in flight, discard stale plan and re-plan
                if self._is_stale(active_gen):
                    with self._lock:
                        if self.state in (SkydiveState.STOPPED, SkydiveState.PAUSED_BY_USER):
                            return
                    continue

                thought = str(plan.get("thought") or "").strip()
                status = str(plan.get("status") or "continue").lower()
                annotations = list(plan.get("annotations") or [])
                actions = list(plan.get("actions") or [])

                if thought:
                    self._history.append(thought)

                self._emit(
                    SkydiveState.RUNNING,
                    thought or "Working…",
                    annotations=annotations,
                )

                if status == "done" or (mode == SkydiveMode.GUIDE and not actions):
                    self._finish(
                        SkydiveState.DONE,
                        thought or "Done.",
                        annotations=annotations,
                    )
                    return
                if status == "blocked":
                    self._finish(
                        SkydiveState.ERROR,
                        thought or "Blocked.",
                        annotations=annotations,
                    )
                    return

                # Execute actions (1 in Default, up to 4 speculative micro-steps in Fastest)
                limit = 4 if tier == SpeedTier.FASTEST else 1
                batch_thumb = frame.thumb_luma
                for idx, action in enumerate(actions[:limit]):
                    if self._is_stale(active_gen):
                        break

                    risk = assess_action_risk(action, mode.value, elements_by_id)
                    if not risk.allowed:
                        self._emit(SkydiveState.RUNNING, risk.reason, annotations=annotations)
                        continue

                    if risk.requires_confirm:
                        pending = PendingConfirmation(
                            action=action,
                            reason=risk.reason,
                            target_hwnd=snapshot.hwnd,
                            elements_by_id=elements_by_id,
                            geometry=geom,
                            generation_id=active_gen,
                        )
                        with self._lock:
                            self.state = SkydiveState.AWAITING_CONFIRM
                            self._pending_confirm = pending
                            self._confirm_approved = False
                            self._confirm_event.clear()
                        self._emit(
                            SkydiveState.AWAITING_CONFIRM,
                            risk.reason,
                            annotations=annotations,
                            pending_confirm=pending,
                        )
                        self._confirm_event.wait()
                        with self._lock:
                            approved = self._confirm_approved
                            self._pending_confirm = None
                            if self._generation_id != active_gen:
                                break
                            if not approved:
                                self._finish(SkydiveState.STOPPED, "Action cancelled by user.")
                                return
                            if not verify_target_hwnd(
                                pending.target_hwnd, self.actuator.get_foreground_hwnd()
                            ):
                                self._finish(
                                    SkydiveState.STOPPED,
                                    "Foreground window changed before confirmation; aborted for safety.",
                                )
                                return
                            self.state = SkydiveState.RUNNING

                    norm_pt, _ = self._resolve_xy(action, elements_by_id, geom)
                    step_anns = list(annotations)
                    el_id = action.get("element_id")
                    if not step_anns and el_id in elements_by_id:
                        el = elements_by_id[el_id]
                        l_n, t_n, r_n, b_n = el.bounds_norm
                        step_anns = [
                            {
                                "kind": "spotlight",
                                "x": el.x_norm,
                                "y": el.y_norm,
                                "w": max(28, r_n - l_n),
                                "h": max(24, b_n - t_n),
                                "label": el.name,
                            }
                        ]
                    self._emit(
                        SkydiveState.RUNNING,
                        thought or f"Running {action.get('type', 'action')}",
                        annotations=step_anns,
                        cursor_norm=norm_pt,
                    )
                    self._execute_single_action(action, elements_by_id, geom)

                    # Speculative micro-batch divergence check between steps
                    if idx + 1 < len(actions[:limit]):
                        next_frame = self.ring_buffer.wait_for_settle(
                            timeout_ms=350,
                            poll_ms=50,
                            cancel_check=lambda: self._is_stale(active_gen),
                        )
                        if next_frame is not None:
                            diff = compute_frame_diff(batch_thumb, next_frame.thumb_luma)
                            batch_thumb = next_frame.thumb_luma
                            if diff > 0.28:
                                break

                if mode == SkydiveMode.GUIDE:
                    msg = thought or "Highlighted on screen."
                    if actions and not annotations:
                        msg = "In Guide mode — toggle to Act to let Rafiq click or open apps."
                    self._finish(
                        SkydiveState.DONE,
                        msg,
                        annotations=annotations,
                    )
                    return

                self.ring_buffer.wait_for_settle(
                    timeout_ms=700,
                    poll_ms=60,
                    cancel_check=lambda: self._is_stale(active_gen),
                )

            self._finish(SkydiveState.DONE, "Reached max steps.")
        except Exception as exc:
            self._finish(SkydiveState.ERROR, str(exc))

    def _finish(
        self,
        state: SkydiveState,
        message: str,
        annotations: Optional[List[Dict[str, Any]]] = None,
        cursor_norm: Optional[tuple] = None,
    ) -> None:
        with self._lock:
            self.state = state
        if self._watchdog is not None:
            self._watchdog.stop()
        self._emit(state, message, annotations=annotations, cursor_norm=cursor_norm)
