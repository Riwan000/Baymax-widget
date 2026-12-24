"""Passes the desktop from a running widget to a newer one without a gap.

The new widget loads completely, hidden, and then asks for the lock. The old
one hands over its state, lets go of the lock, tray icon and hotkeys, but
leaves Rafiq standing until the new one says it is running. If that one dies
first, the old one takes everything back."""

from datetime import datetime
import logging
import os
import time

from PySide6.QtCore import QObject, QTimer

import widget_control as control

logger = logging.getLogger("rafiq.handover")

REQUEST_NAME = "_takeover.json"
REPLY_NAME = "_takeover_reply.json"
STATE_NAME = "_handover.json"
RUNNING_NAME = control.RUNNING_NAME

CHECK_MS = 250
LEAVING_CHECK_MS = 50
KEEPER_CHECK_MS = 15_000
ANSWER_TIMEOUT_SECONDS = 5
# How long the successor has to come for the lock, and then again to report.
SUCCESSOR_TIMEOUT_SECONDS = 10

ERGONOMICS_FIELDS = (
    "focus_streak_mins", "total_focus_mins_today", "breaks_count", "water_count",
    "_last_eye_alert_streak", "_last_posture_alert_streak", "_last_water_alert_streak",
    "_was_idle", "_streak_seconds", "_focus_seconds_today",
)
FOCUS_FIELDS = (
    "duration_minutes", "duration_seconds", "remaining_seconds", "is_running",
    "is_paused", "task_topic", "last_water_time", "water_reminder_due",
)


def request_takeover(lock):
    """Asks the running widget to make room. Returns its state once this process
    holds the lock; exits when it is busy or doesn't answer."""
    for name in (REPLY_NAME, STATE_NAME):
        (control.STATUS_DIR / name).unlink(missing_ok=True)
    control.write_json(REQUEST_NAME, {"pid": os.getpid(), "time": time.time()})
    deadline = time.monotonic() + ANSWER_TIMEOUT_SECONDS
    try:
        while time.monotonic() < deadline:
            if lock.tryLock(50):
                return control.read_json(STATE_NAME)
            if control.read_json(REPLY_NAME).get("to") == os.getpid():
                logger.info("The running widget is busy; trying again later")
                raise SystemExit(control.EXIT_BUSY)
            time.sleep(0.03)
    finally:
        (control.STATUS_DIR / REQUEST_NAME).unlink(missing_ok=True)
    logger.warning("The running widget didn't answer the takeover")
    raise SystemExit(control.EXIT_NO_ANSWER)


def announce_running(stamp, is_busy=False):
    """Tells the keeper what is running and whether an update has to wait, and
    a predecessor that it can go."""
    control.write_json(RUNNING_NAME, {"pid": os.getpid(), "stamp": stamp, "busy": is_busy})


def collect_counters():
    """The counts that live only in memory. Updates would otherwise set the
    day's water and the running focus sprint back to zero."""
    from companion.focus_timer import get_focus_timer
    from companion.health.sensor import health_manager

    ergonomics = health_manager.ergonomics
    late_night = health_manager.circadian._last_alerted_late_night
    timer = get_focus_timer()
    return {
        "day": ergonomics._today.isoformat(),
        "ergonomics": {name: getattr(ergonomics, name) for name in ERGONOMICS_FIELDS},
        "late_night": late_night.isoformat() if late_night else None,
        "focus": {name: getattr(timer, name) for name in FOCUS_FIELDS},
    }


def restore_counters(counters):
    from companion.focus_timer import get_focus_timer
    from companion.health.sensor import health_manager

    ergonomics = health_manager.ergonomics
    if counters.get("day") == ergonomics._today.isoformat():
        _restore(ergonomics, ERGONOMICS_FIELDS, counters.get("ergonomics"))
    if counters.get("late_night"):
        health_manager.circadian._last_alerted_late_night = datetime.fromisoformat(counters["late_night"])
    _restore(get_focus_timer(), FOCUS_FIELDS, counters.get("focus"))


def _restore(target, fields, values):
    for name in fields:
        # A field the other version doesn't have, or has as something else,
        # keeps its default.
        value = (values or {}).get(name)
        if isinstance(value, (type(getattr(target, name, None)), int, float)):
            setattr(target, name, value)


class HandoverResponder(QObject):
    """The running widget's side: leaves when switched off or replaced."""

    def __init__(self, app, lock, stamp, is_busy, collect_state, let_go, take_back, parent=None):
        super().__init__(parent)
        self._app = app
        self._lock = lock
        self._stamp = stamp
        self._is_busy = is_busy
        self._was_busy = False
        self._collect_state = collect_state
        self._let_go = let_go
        self._take_back = take_back
        self._successor_had_lock = False
        self._leave_at = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.check)
        self._keeper_timer = QTimer(self)
        self._keeper_timer.timeout.connect(self.check_keeper)

    def start(self):
        self._timer.start(CHECK_MS)
        self._keeper_timer.start(KEEPER_CHECK_MS)
        self.check_keeper()

    def check_keeper(self):
        try:
            control.ensure_keeper()
        except OSError:
            logger.exception("The keeper could not be started")

    def check(self):
        if self._leave_at is not None:
            self._watch_successor()
            return
        if control.is_off():
            logger.info("Switched off in the Console")
            self._timer.stop()
            self._app.quit()
            return
        is_busy = self._is_busy()
        if is_busy != self._was_busy:
            announce_running(self._stamp, is_busy)
            self._was_busy = is_busy
        request = control.read_json(REQUEST_NAME)
        if not self._is_current(request):
            return
        if is_busy:
            control.write_json(REPLY_NAME, {"to": request["pid"]})
            return
        logger.info("Handing over to the new version, pid %s", request["pid"])
        self._keeper_timer.stop()
        try:
            control.write_json(STATE_NAME, self._collect_state())
        except Exception:
            # The successor starts with defaults; that beats never updating.
            logger.exception("Collecting the state failed")
        try:
            self._let_go()
        except Exception:
            logger.exception("Letting go failed")
        self._successor_had_lock = False
        self._leave_at = time.monotonic() + SUCCESSOR_TIMEOUT_SECONDS
        self._timer.setInterval(LEAVING_CHECK_MS)
        self._lock.unlock()
        control.remove_released_lock()

    def _watch_successor(self):
        if control.running_widget().get("pid") not in (None, os.getpid()):
            self._timer.stop()
            self._app.quit()
            return
        if control.widget_is_running():
            self._successor_had_lock = True
            if time.monotonic() > self._leave_at + SUCCESSOR_TIMEOUT_SECONDS:
                logger.warning("The new version holds the lock but never reported; leaving")
                self._timer.stop()
                self._app.quit()
            return
        # Free again: it died. Or it never came for it, having given up waiting.
        if not self._successor_had_lock and time.monotonic() < self._leave_at:
            return
        if not self._lock.tryLock(0):
            return
        logger.warning("The new version didn't make it; carrying on")
        self._leave_at = None
        self._timer.setInterval(CHECK_MS)
        self._keeper_timer.start(KEEPER_CHECK_MS)
        announce_running(self._stamp, self._was_busy)
        self._take_back()

    @staticmethod
    def _is_current(request):
        sent = request.get("time")
        return (
            isinstance(request.get("pid"), int)
            and isinstance(sent, (int, float))
            and abs(time.time() - sent) < ANSWER_TIMEOUT_SECONDS
        )
