"""Unit tests for Baymax developer health, circadian sleep, and ergonomics sensors."""

from datetime import datetime, timedelta
import tempfile
from pathlib import Path
import pytest

from companion.brain import memory
from companion.health.sensor import (
    CircadianTracker,
    ErgonomicsTracker,
    FrustrationDetector,
    HealthManager,
    get_windows_idle_seconds,
)


@pytest.fixture
def temp_db(tmp_path):
    """Provides a fresh isolated SQLite database for testing."""
    db_file = tmp_path / "test_health.db"
    memory.init_db(db_path=db_file)
    return db_file


def test_get_windows_idle_seconds():
    """Ensures get_windows_idle_seconds returns a non-negative float without throwing."""
    idle = get_windows_idle_seconds()
    assert isinstance(idle, float)
    assert idle >= 0.0


def test_circadian_wake_detection_and_sleep_estimation(temp_db):
    tracker = CircadianTracker(db_path=temp_db)

    # 1. Simulate user active at 11:30 PM prior night (2026-10-21 23:30:00)
    prior_night = datetime(2026, 10, 21, 23, 30, 0)
    tracker.record_activity(now=prior_night, idle_seconds=10.0)

    # 2. Simulate user waking up next morning at 7:00 AM (2026-10-22 07:00:00) - ~7.5 hours rest
    wake_morning = datetime(2026, 10, 22, 7, 0, 0)
    alert = tracker.record_activity(now=wake_morning, idle_seconds=5.0)

    # Late night guard should not trigger in the morning
    assert alert is None

    status = tracker.get_status()
    assert status["wake_time"] == "07:00:00"
    assert status["rest_hours"] == 7.5
    assert status["deficit"] is False


def test_circadian_sleep_deficit_flag(temp_db):
    tracker = CircadianTracker(db_path=temp_db)

    # 1. Prior night active until 2:30 AM
    prior_night = datetime(2026, 10, 21, 2, 30, 0)
    tracker.record_activity(now=prior_night, idle_seconds=10.0)

    # 2. Wake at 7:00 AM (only 4.5 hours of sleep)
    wake_morning = datetime(2026, 10, 21, 7, 0, 0)
    tracker.record_activity(now=wake_morning, idle_seconds=5.0)

    status = tracker.get_status()
    assert status["rest_hours"] == 4.5
    assert status["deficit"] is True


def test_circadian_late_night_guard(temp_db):
    tracker = CircadianTracker(db_path=temp_db)

    # Active at 2:15 AM
    late_night = datetime(2026, 10, 22, 2, 15, 0)
    alert = tracker.record_activity(now=late_night, idle_seconds=10.0)

    assert alert is not None
    assert "Late-Night Guard" in alert
    assert "prefrontal cortex" in alert


def test_ergonomics_focus_streak_and_eye_strain(temp_db):
    tracker = ErgonomicsTracker(db_path=temp_db)

    start = datetime(2026, 10, 22, 10, 0, 0)
    tracker._last_update_time = start

    # Advance 21 minutes of continuous activity
    t21 = start + timedelta(minutes=21)
    alerts = tracker.update(idle_seconds=10.0, now=t21)

    assert tracker.focus_streak_mins == 21
    assert any("20-20-20" in a for a in alerts)

    # Advance to 55 minutes continuous focus
    t55 = start + timedelta(minutes=55)
    alerts_55 = tracker.update(idle_seconds=10.0, now=t55)
    assert tracker.focus_streak_mins == 55
    assert any("Posture & Ergonomics" in a for a in alerts_55)


def test_ergonomics_breaks_and_reset(temp_db):
    tracker = ErgonomicsTracker(db_path=temp_db)

    start = datetime(2026, 10, 22, 10, 0, 0)
    tracker._last_update_time = start
    tracker.update(idle_seconds=10.0, now=start + timedelta(minutes=30))
    assert tracker.focus_streak_mins == 30

    # User steps away for 6 minutes (idle_seconds = 360)
    tracker.update(idle_seconds=360.0, now=start + timedelta(minutes=36))
    assert tracker.focus_streak_mins == 0
    assert tracker.breaks_count == 1


def test_frustration_cortisol_spike():
    detector = FrustrationDetector(spike_threshold=3, window_seconds=600)
    now = datetime(2026, 10, 22, 14, 0, 0)

    assert detector.record_error(now=now) is None
    assert detector.record_error(now=now + timedelta(minutes=2)) is None

    alert = detector.record_error(now=now + timedelta(minutes=4))
    assert alert is not None
    assert "Cortisol spike detected" in alert
    assert "Fist bump? 👊" in alert

    # Reset
    detector.reset()
    assert len(detector.error_timestamps) == 0


def test_health_manager_integration(temp_db):
    manager = HealthManager(db_path=temp_db)
    now = datetime(2026, 10, 22, 11, 0, 0)

    manager.ergonomics._last_update_time = now
    manager.update(idle_seconds=15.0, now=now + timedelta(minutes=25))

    manager.ergonomics.log_water(2)

    summary = manager.get_health_summary()
    assert summary["focus_streak_mins"] == 25
    assert summary["water_count"] == 2

    card = manager.format_summary_card()
    assert "BAYMAX HEALTHCARE VITALS" in card
    assert "Current Focus Streak: 25 mins" in card
    assert "Water Logged: 2 glasses" in card
