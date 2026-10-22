"""Baymax developer health, circadian sleep, and ergonomics module."""

from companion.health.sensor import (
    CircadianTracker,
    ErgonomicsTracker,
    FrustrationDetector,
    HealthManager,
    get_windows_idle_seconds,
    health_manager,
)

__all__ = [
    "get_windows_idle_seconds",
    "CircadianTracker",
    "ErgonomicsTracker",
    "FrustrationDetector",
    "HealthManager",
    "health_manager",
]
