"""Pomodoro Focus Sprint Timer & Hydration Reminder Manager for Rafiq.

Provides a configurable focus sprint (Pomodoro technique) with:
- Configurable countdown timer (e.g. 15m, 25m, 30m, 45m, 60m, or custom)
- Progress tracking (0.0 to 1.0)
- Post-sprint reflection journaling
- Hourly hydration tracking with pixelated reminder triggers
"""

import time
from typing import Optional
from PySide6.QtCore import QObject, QTimer, Signal

from companion.brain import memory
from companion.health.sensor import health_manager


class FocusTimerManager(QObject):
    # Signals for UI and Avatar integration
    tick = Signal(int, float)             # remaining_seconds, progress (0.0 .. 1.0)
    sprint_started = Signal()
    sprint_paused = Signal()
    sprint_resumed = Signal()
    sprint_reset = Signal()
    sprint_completed = Signal(int)        # duration_minutes
    duration_changed = Signal(int)        # duration_minutes
    hydration_updated = Signal(int, bool) # (water_count, reminder_due)

    DEFAULT_DURATION_MINUTES = 45
    SPRINT_DURATION_SECONDS = DEFAULT_DURATION_MINUTES * 60  # Backwards compatibility
    HYDRATION_INTERVAL_SECONDS = 60 * 60  # 1 hour reminder interval

    def __init__(self):
        super().__init__()
        self.duration_minutes = self.DEFAULT_DURATION_MINUTES
        self.duration_seconds = self.duration_minutes * 60
        self.remaining_seconds = self.duration_seconds
        self.is_running = False
        self.is_paused = False
        self.task_topic = ""
        self.last_water_time = time.time()
        self.water_reminder_due = False

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    def set_duration(self, minutes: int):
        """Sets the focus sprint duration in minutes (1 to 180)."""
        minutes = max(1, min(180, int(minutes)))
        self.duration_minutes = minutes
        self.duration_seconds = minutes * 60
        if not self.is_running:
            self.remaining_seconds = self.duration_seconds
            self._emit_tick()
        self.duration_changed.emit(self.duration_minutes)

    def start_sprint(self, task_topic: str = ""):
        self.task_topic = task_topic
        if not self.is_running:
            self.remaining_seconds = self.duration_seconds
        self.is_running = True
        self.is_paused = False
        self.sprint_started.emit()
        self._emit_tick()

    def pause_sprint(self):
        if self.is_running and not self.is_paused:
            self.is_paused = True
            self.sprint_paused.emit()

    def resume_sprint(self):
        if self.is_running and self.is_paused:
            self.is_paused = False
            self.sprint_resumed.emit()

    def reset_sprint(self):
        self.is_running = False
        self.is_paused = False
        self.remaining_seconds = self.duration_seconds
        self.sprint_reset.emit()
        self._emit_tick()

    def finish_sprint_early(self):
        if self.is_running:
            self.is_running = False
            self.is_paused = False
            self.remaining_seconds = self.duration_seconds
            self._handle_completion()

    @property
    def progress(self) -> float:
        """Returns 0.0 to 1.0 progress of the sprint."""
        if not self.is_running and self.remaining_seconds == self.duration_seconds:
            return 0.0
        elapsed = max(0, self.duration_seconds - self.remaining_seconds)
        return min(1.0, max(0.0, elapsed / float(self.duration_seconds)))

    @property
    def formatted_time(self) -> str:
        mins = self.remaining_seconds // 60
        secs = self.remaining_seconds % 60
        return f"{mins:02d}:{secs:02d}"

    def log_water(self, glasses: int = 1):
        """Logs water intake and resets the hourly reminder."""
        health_manager.ergonomics.log_water(glasses)
        self.last_water_time = time.time()
        self.water_reminder_due = False
        self.hydration_updated.emit(self.water_count, False)

    def snooze_water_reminder(self, minutes: int = 15):
        """Delays the next hydration reminder by `minutes` without logging water."""
        snooze_seconds = max(60, int(minutes) * 60)
        self.last_water_time = time.time() - max(0, self.HYDRATION_INTERVAL_SECONDS - snooze_seconds)
        self.water_reminder_due = False
        self.hydration_updated.emit(self.water_count, False)

    @property
    def water_count(self) -> int:
        return health_manager.ergonomics.water_count

    @property
    def minutes_until_water_reminder(self) -> int:
        elapsed = time.time() - self.last_water_time
        remaining = max(0, self.HYDRATION_INTERVAL_SECONDS - elapsed)
        return int(remaining // 60)

    def _on_tick(self):
        # 1. Focus countdown
        if self.is_running and not self.is_paused:
            if self.remaining_seconds > 0:
                self.remaining_seconds -= 1
                self._emit_tick()
                if self.remaining_seconds == 0:
                    self.is_running = False
                    self._handle_completion()

        # 2. Hourly hydration check
        elapsed_since_water = time.time() - self.last_water_time
        should_remind = elapsed_since_water >= self.HYDRATION_INTERVAL_SECONDS
        if should_remind != self.water_reminder_due:
            self.water_reminder_due = should_remind
            self.hydration_updated.emit(self.water_count, self.water_reminder_due)

    def _emit_tick(self):
        self.tick.emit(self.remaining_seconds, self.progress)

    def _handle_completion(self):
        self.sprint_completed.emit(self.duration_minutes)


# Global singleton instance
_focus_timer_instance: Optional[FocusTimerManager] = None


def get_focus_timer() -> FocusTimerManager:
    global _focus_timer_instance
    if _focus_timer_instance is None:
        _focus_timer_instance = FocusTimerManager()
    return _focus_timer_instance
