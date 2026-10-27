"""Developer health, circadian sleep rhythm, and ergonomics tracking for Baymax.

Monitors Windows idle times (via GetLastInputInfo), continuous screen focus,
eye strain (20-20-20 rule), posture, sleep/wake cycles, and frustration spikes.
"""

import ctypes
from datetime import datetime, time as dtime, timedelta
import os
from pathlib import Path
import sys
import threading
from typing import Any, Dict, List, Optional

from companion.brain import memory


def get_windows_idle_seconds() -> float:
    """Returns the number of seconds since the last keyboard or mouse input across Windows."""
    if sys.platform != "win32":
        return 0.0

    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tick = ctypes.windll.kernel32.GetTickCount()
            millis = (tick - lii.dwTime) & 0xFFFFFFFF
            return max(0.0, float(millis) / 1000.0)
    except Exception:
        pass
    return 0.0


class CircadianTracker:
    """Tracks sleep and wake times, detects morning awakening and late-night coding."""

    def __init__(self, db_path=memory.DB_PATH):
        self.db_path = db_path
        self._last_alerted_late_night = None

    def record_activity(self, now: Optional[datetime] = None, idle_seconds: float = 0.0) -> Optional[str]:
        """Evaluates user activity for wake detection, bedtime tracking, and late-night guard.

        Returns an alert message string if a critical event (like late-night guard) fires.
        """
        now = now or datetime.now()
        date_str = now.strftime("%Y-%m-%d")
        time_str = now.strftime("%H:%M:%S")

        # 1. Update or retrieve last active timestamp
        last_active_str = memory.get_profile_value("last_active_timestamp", db_path=self.db_path)
        last_active_dt = None
        if last_active_str:
            try:
                last_active_dt = datetime.fromisoformat(last_active_str)
            except Exception:
                pass

        # If user is currently active (idle < 60s)
        if idle_seconds < 60:
            # Wake detection: between 05:00 and 12:00, with no wake recorded today yet
            if 5 <= now.hour < 12:
                latest_sleep = memory.get_latest_sleep(db_path=self.db_path)
                today_has_wake = latest_sleep and latest_sleep.get("date") == date_str and latest_sleep.get("wake_time")

                if not today_has_wake:
                    # Estimate rest duration if we know last active time from prior night
                    rest_hours = None
                    sleep_time_str = None
                    if last_active_dt and (now - last_active_dt).total_seconds() >= 14400:  # >= 4 hours rest
                        rest_hours = (now - last_active_dt).total_seconds() / 3600.0
                        sleep_time_str = last_active_dt.strftime("%H:%M:%S")

                    deficit_flag = 1 if (rest_hours is not None and rest_hours < 6.5) else 0
                    memory.log_sleep_wake(
                        date_str=date_str,
                        wake_time=time_str,
                        sleep_time=sleep_time_str,
                        duration_hours=round(rest_hours, 1) if rest_hours else None,
                        db_path=self.db_path,
                    )
                    if now.hour < 8:
                        try:
                            from companion.game.engine import get_game_engine
                            get_game_engine(self.db_path).unlock_achievement("early_bird")
                        except Exception:
                            pass

            # Bedtime tracking: if active after 22:00 or before 05:00, update tonight's latest sleep timestamp
            if now.hour >= 22 or now.hour < 5:
                memory.log_sleep_wake(
                    date_str=date_str,
                    sleep_time=time_str,
                    db_path=self.db_path,
                )

            # Persist current active timestamp
            memory.set_profile_value("last_active_timestamp", now.isoformat(), db_path=self.db_path)

            # Late-Night Guard: Alert if active between 01:30 AM and 05:00 AM
            if (now.hour == 1 and now.minute >= 30) or (2 <= now.hour < 5):
                # Don't alert more than once every 60 minutes
                if not self._last_alerted_late_night or (now - self._last_alerted_late_night).total_seconds() >= 3600:
                    self._last_alerted_late_night = now
                    try:
                        from companion.game.engine import get_game_engine
                        game = get_game_engine(self.db_path)
                        game.unlock_achievement("night_owl")
                        game.adjust_hp(-10, "Late-night work")
                    except Exception:
                        pass
                    return (
                        f"🌙 Late-Night Guard: It is {now.strftime('%I:%M %p')}. "
                        "Executive prefrontal cortex function is compromised past 1:30 AM. "
                        "Nothing good is ever committed after 2 AM. Please get some rest, Riwano."
                    )

        return None

    def get_status(self) -> Dict[str, Any]:
        """Returns the latest circadian status."""
        sleep_entry = memory.get_latest_sleep(db_path=self.db_path) or {}
        now = datetime.now()
        is_late_night = (now.hour == 1 and now.minute >= 30) or (2 <= now.hour < 5)

        return {
            "today_date": now.strftime("%Y-%m-%d"),
            "wake_time": sleep_entry.get("wake_time"),
            "sleep_time": sleep_entry.get("sleep_time"),
            "rest_hours": sleep_entry.get("rest_hours"),
            "deficit": bool(sleep_entry.get("rest_hours") and sleep_entry["rest_hours"] < 6.5),
            "is_late_night": is_late_night,
        }


class ErgonomicsTracker:
    """Tracks continuous screen focus streaks, eye strain (20-20-20), posture, and breaks."""

    def __init__(self, db_path=memory.DB_PATH):
        self.db_path = db_path
        self.focus_streak_mins = 0
        self.total_focus_mins_today = 0
        self.breaks_count = 0
        self.water_count = 0
        self._last_update_time = datetime.now()
        self._last_eye_alert_streak = 0
        self._last_posture_alert_streak = 0
        self._last_water_alert_streak = 0
        self._was_idle = False
        self._streak_seconds = 0.0
        self._focus_seconds_today = 0.0
        self._last_focus_xp_streak = 0
        self._today = self._last_update_time.date()
        # update() is called from both the Qt poll timer and the Telegram watcher thread
        self._lock = threading.Lock()

    def update(self, idle_seconds: float, now: Optional[datetime] = None) -> List[str]:
        """Updates focus streaks and break counts based on idle duration.

        Returns list of newly triggered alert notifications.
        """
        with self._lock:
            return self._update_locked(idle_seconds, now or datetime.now())

    def _update_locked(self, idle_seconds, now):
        alerts = []
        elapsed_seconds = max(0.0, (now - self._last_update_time).total_seconds())
        self._last_update_time = now

        # Reset daily counters at midnight
        if now.date() != self._today:
            self._today = now.date()
            self._focus_seconds_today = 0.0
            self.total_focus_mins_today = 0
            self.breaks_count = 0
            self.water_count = 0

        # Consider user idle if no input for 5 minutes (300 seconds)
        is_currently_idle = idle_seconds >= 300.0

        if is_currently_idle:
            if not self._was_idle and self.focus_streak_mins >= 5:
                # User just stepped away for a break
                self.breaks_count += 1
                memory.log_health_vitals(
                    focus_mins=self.focus_streak_mins,
                    breaks_count=self.breaks_count,
                    db_path=self.db_path,
                )
                try:
                    from companion.game.engine import get_game_engine
                    game = get_game_engine(self.db_path)
                    game.advance_quest("quest_breaks", 1)
                    game.adjust_energy(15, "Break taken")
                    game.adjust_hp(15, "Postural rest")
                    game.add_xp(25, "Took healthy break 🧘")
                except Exception:
                    pass
            self._was_idle = True
            self._streak_seconds = 0.0
            self.focus_streak_mins = 0
            self._last_focus_xp_streak = 0
            self._last_eye_alert_streak = 0
            self._last_posture_alert_streak = 0
            return alerts

        # User is active. Accumulate fractional seconds: the daemon polls every
        # ~2s, so flooring each gap to whole minutes would never advance.
        self._was_idle = False
        self._streak_seconds += elapsed_seconds
        self._focus_seconds_today += elapsed_seconds
        self.focus_streak_mins = int(self._streak_seconds // 60)
        self.total_focus_mins_today = int(self._focus_seconds_today // 60)

        # Award focus XP and advance quest every 15m of continuous work
        if self.focus_streak_mins >= 15 and (self.focus_streak_mins - self._last_focus_xp_streak) >= 15:
            self._last_focus_xp_streak = self.focus_streak_mins
            try:
                from companion.game.engine import get_game_engine
                game = get_game_engine(self.db_path)
                game.advance_quest("quest_focus", 15)
                game.add_xp(15, f"{self.focus_streak_mins}m Deep focus streak ⚡")
                if self.focus_streak_mins >= 60:
                    game.unlock_achievement("hyperfocus")
            except Exception:
                pass

        # 1. 20-20-20 Eye Strain Alert (every 20 mins of focus)
        if self.focus_streak_mins >= 20 and (self.focus_streak_mins - self._last_eye_alert_streak) >= 20:
            self._last_eye_alert_streak = self.focus_streak_mins
            alerts.append(
                "👁️ 20-20-20 Eye Strain Check: You have been focusing for "
                f"{self.focus_streak_mins} minutes. Look at an object 20 feet away for 20 seconds."
            )

        # 2. Ergonomic Posture & Shoulder Stretch (every 50-60 mins of focus)
        if self.focus_streak_mins >= 50 and (self.focus_streak_mins - self._last_posture_alert_streak) >= 50:
            self._last_posture_alert_streak = self.focus_streak_mins
            alerts.append(
                "🧘 Posture & Ergonomics: Roll your shoulders back and sit upright. "
                "Release cervical neck tension with a slow 10-second stretch."
            )

        # 3. Hydration Reminder (every 90 mins of focus)
        if self.focus_streak_mins >= 90 and (self.focus_streak_mins - self._last_water_alert_streak) >= 90:
            self._last_water_alert_streak = self.focus_streak_mins
            alerts.append("💧 Hydration Check: Please drink a glass of water. Cognitive clarity depends on hydration.")

        return alerts

    def log_water(self, glasses: int = 1):
        """Records water intake."""
        self.water_count += glasses
        memory.log_health_vitals(
            focus_mins=self.focus_streak_mins,
            water_logged=self.water_count,
            breaks_count=self.breaks_count,
            db_path=self.db_path,
        )
        try:
            from companion.game.engine import get_game_engine
            game = get_game_engine(self.db_path)
            game.advance_quest("quest_water", glasses)
            game.adjust_hp(15 * glasses, "Hydration")
            game.add_xp(20 * glasses, f"Drank {glasses} glass of water 💧")
            if self.water_count >= 5:
                game.unlock_achievement("hydro_homie")
        except Exception:
            pass


class FrustrationDetector:
    """Detects rapid consecutive error spikes and offers de-escalation."""

    def __init__(self, spike_threshold: int = 3, window_seconds: float = 600.0):
        self.spike_threshold = spike_threshold
        self.window_seconds = window_seconds
        self.error_timestamps: List[datetime] = []
        self._alerted = False

    def record_error(self, now: Optional[datetime] = None) -> Optional[str]:
        """Logs an error occurrence and returns a cortisol warning if 3+ errors occurred in 10 mins."""
        now = now or datetime.now()
        cutoff = now - timedelta(seconds=self.window_seconds)
        self.error_timestamps = [t for t in self.error_timestamps if t >= cutoff]
        self.error_timestamps.append(now)

        if len(self.error_timestamps) >= self.spike_threshold and not self._alerted:
            self._alerted = True
            return (
                "⚠️ Cortisol spike detected. You have encountered "
                f"{len(self.error_timestamps)} errors in the last 10 minutes. "
                "Would you like me to diagnose this error while you stretch? Fist bump? 👊 Balalala~"
            )
        return None

    def reset(self):
        """Resets the error history upon bug resolution or fistbump."""
        self.error_timestamps.clear()
        self._alerted = False


class HealthManager:
    """Unified healthcare manager coordinating circadian, ergonomics, and frustration sensors."""

    def __init__(self, db_path=memory.DB_PATH):
        self.db_path = db_path
        self.circadian = CircadianTracker(db_path=db_path)
        self.ergonomics = ErgonomicsTracker(db_path=db_path)
        self.frustration = FrustrationDetector()

    def update(self, idle_seconds: Optional[float] = None, now: Optional[datetime] = None) -> List[str]:
        """Polls sensors, updates state, and returns any health alerts that triggered."""
        if idle_seconds is None:
            idle_seconds = get_windows_idle_seconds()
        now = now or datetime.now()

        alerts = []

        # 1. Circadian check (wake / sleep / late-night)
        circ_alert = self.circadian.record_activity(now=now, idle_seconds=idle_seconds)
        if circ_alert:
            alerts.append(circ_alert)

        # 2. Ergonomics check (focus streak / 20-20-20 / posture / water)
        ergo_alerts = self.ergonomics.update(idle_seconds=idle_seconds, now=now)
        alerts.extend(ergo_alerts)

        return alerts

    def get_health_summary(self) -> Dict[str, Any]:
        """Returns comprehensive snapshot of current developer health vitals."""
        circ = self.circadian.get_status()
        return {
            "focus_streak_mins": self.ergonomics.focus_streak_mins,
            "total_focus_mins_today": self.ergonomics.total_focus_mins_today,
            "breaks_count": self.ergonomics.breaks_count,
            "water_count": self.ergonomics.water_count,
            "is_late_night": circ["is_late_night"],
            "wake_time": circ.get("wake_time"),
            "sleep_time": circ.get("sleep_time"),
            "rest_hours": circ.get("rest_hours"),
            "sleep_deficit": circ.get("deficit", False),
        }

    def format_summary_card(self) -> str:
        """Renders a friendly Baymax health card."""
        s = self.get_health_summary()
        rest_display = f"{s['rest_hours']}h" if s.get("rest_hours") else "Not logged"
        deficit_mark = " (⚠️ mild deficit)" if s.get("sleep_deficit") else " (✅ well rested)"

        card = [
            "🏥 BAYMAX HEALTHCARE VITALS:",
            f"- Current Focus Streak: {s['focus_streak_mins']} mins",
            f"- Total Focus Today: {s['total_focus_mins_today']} mins",
            f"- Breaks Taken: {s['breaks_count']}",
            f"- Water Logged: {s['water_count']} glasses",
            f"- Last Rest: {rest_display}{deficit_mark if s.get('rest_hours') else ''}",
        ]
        if s.get("is_late_night"):
            card.append("- 🌙 Warning: Coding during late-night circadian low (past 1:30 AM).")
        return "\n".join(card)


# Default singleton instance
health_manager = HealthManager()
