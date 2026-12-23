import pytest
from companion.focus_timer import FocusTimerManager


def test_focus_timer_default_duration():
    timer = FocusTimerManager()
    assert timer.duration_minutes == 45
    assert timer.duration_seconds == 45 * 60
    assert timer.remaining_seconds == 45 * 60
    assert timer.progress == 0.0
    assert timer.formatted_time == "45:00"


def test_focus_timer_set_duration():
    timer = FocusTimerManager()
    # Change to 25 minutes (standard pomodoro)
    timer.set_duration(25)
    assert timer.duration_minutes == 25
    assert timer.duration_seconds == 25 * 60
    assert timer.remaining_seconds == 25 * 60
    assert timer.progress == 0.0
    assert timer.formatted_time == "25:00"

    # Clamping checks
    timer.set_duration(0)
    assert timer.duration_minutes == 1

    timer.set_duration(300)
    assert timer.duration_minutes == 180


def test_focus_timer_progress_calculation():
    timer = FocusTimerManager()
    timer.set_duration(10)  # 600 seconds
    timer.start_sprint()
    assert timer.is_running is True

    # 300 seconds left = 50%
    timer.remaining_seconds = 300
    assert timer.progress == 0.5
    assert timer.formatted_time == "05:00"

    # Reset
    timer.reset_sprint()
    assert timer.is_running is False
    assert timer.remaining_seconds == 600
    assert timer.progress == 0.0
