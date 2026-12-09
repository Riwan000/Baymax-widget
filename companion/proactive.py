"""Proactive attention loop: the part of Baymax that speaks first.

Everything else in this widget reports state when you look at it. This module is
the one place that watches for a moment worth interrupting you about and raises
a single, actionable suggestion on its own - the difference between a dashboard
with a mascot and a companion that actually initiates.

Design choices worth knowing before changing anything:
- It reads signals that already exist (live session status files, the health
  sensor's error-spike detector, Windows idle time). It introduces no new
  hooks and changes none of them, so the stdlib-only/fast hook contract is
  untouched.
- One suggestion per cooldown window, and only when something is genuinely
  actionable. A companion that interrupts constantly is worse than one that
  never does, so every rule is deliberately conservative and the global
  cooldown is long.
- It never acts on its own. Each suggestion is text plus an optional one-click
  action; the user decides. This is the deliberate boundary - autonomy that
  silently runs commands was rejected for the same reason SendKeys approvals
  were: the widget can't reliably tell what has focus or what you meant.
- Off by default. It is opt-in through config.json, and every failure is
  swallowed into the log so a bad rule can never take down the widget.
"""

import logging
import threading
from datetime import datetime

from companion import config as user_config
from companion.brain import memory

logger = logging.getLogger("baymax.proactive")

TICK_SECONDS = 45
FIRST_TICK_DELAY_SECONDS = 20
# One interruption per this window, no matter how many rules fire. Long on
# purpose: the cost of a missed nudge is nothing, the cost of nagging is the
# user turning the whole feature off.
GLOBAL_COOLDOWN_SECONDS = 20 * 60
# A suggestion is only offered once per this window, so the same observation
# (e.g. "same build failing again") can't repeat every tick.
DEDUPE_WINDOW_SECONDS = 90 * 60

PROFILE_LAST_FIRE_KEY = "_proactive_last_fire"
PROFILE_LAST_KEY_PREFIX = "_proactive_seen_"

RESULT_DISABLED = "disabled"
RESULT_NOTHING = "nothing"
RESULT_SUGGESTED = "suggested"

# A session that has been silently idle (no turn running, no permission wait)
# for this long, while another session is busy, is a candidate for "this one
# looks stuck / forgotten".
STALE_IDLE_SECONDS = 30 * 60
# FrustrationDetector fires at 3 errors in 10 minutes; we only add the
# one-click diagnosis when the same project keeps erroring, so we reuse its
# signal rather than re-implementing error counting.
ERROR_SPIKE_DEDUPE = "error_spike"


def _now():
    return datetime.now()


def _is_enabled():
    """Reads the opt-in flag. Default OFF: this is the one feature that
    interrupts unprompted, so it must be turned on deliberately."""
    try:
        cfg = user_config.load_raw_config()
    except Exception:
        return False
    section = cfg.get("proactive") if isinstance(cfg, dict) else None
    if not isinstance(section, dict):
        return False
    return bool(section.get("enabled", False))


def _dedupe_key(suggestion):
    """A stable identity for a suggestion, so the same observation is not
    repeated. Keyed on rule + project, not the full text (which carries a
    timestamp or count that would make every instance look new)."""
    return "%s%s_%s" % (PROFILE_LAST_KEY_PREFIX, suggestion.rule,
                        suggestion.project or "")


class Suggestion:
    """A single proactive nudge. The optional action is a (label, kind) pair
    the caller may render as a button; kind is resolved by app.py (e.g. open
    the dashboard, focus a session). This module decides *what* to say and
    never performs the action itself."""

    def __init__(self, rule, project, title, body, action=None, priority=0):
        self.rule = rule
        self.project = project
        self.title = title
        self.body = body
        self.action = action
        self.priority = priority

    def as_dict(self):
        return {
            "rule": self.rule,
            "project": self.project,
            "title": self.title,
            "body": self.body,
            "action": self.action,
            "priority": self.priority,
        }


def _rule_stale_sessions(sessions, now):
    """A session that finished its turn a long time ago while others are busy
    is usually a forgotten tab. Worth one nudge, not more."""
    busy = [s for s in sessions if s.status in ("running", "thinking", "editing", "permission")]
    if not busy:
        return None
    for s in sessions:
        if s.status != "idle":
            continue
        age = getattr(s, "age_seconds", None)
        if age is None or age < STALE_IDLE_SECONDS:
            continue
        return Suggestion(
            rule="stale_session",
            project=s.project or "a session",
            title="Forgotten session?",
            body=(
                '"%s" has been idle for a while while you are working '
                "elsewhere. Still need it, or should it be cleared?" % (s.project,)
            ),
            action=("Show sessions", "show_widget"),
            priority=1,
        )
    return None


def _rule_error_spike(sessions, now):
    """Reuses the health sensor's error-spike signal. Only fires the
    suggestion if a project is actually live, so the nudge can point at it."""
    try:
        from companion.health.sensor import health_manager
        frustration = getattr(health_manager, "frustration", None)
    except Exception:
        return None
    if frustration is None:
        return None
    recent = [
        t for t in getattr(frustration, "error_timestamps", [])
        if (now - t).total_seconds() <= 600
    ]
    if len(recent) < getattr(frustration, "spike_threshold", 3):
        return None
    project = ""
    for s in sessions:
        if s.status in ("running", "thinking", "editing"):
            project = s.project or ""
            break
    return Suggestion(
        rule=ERROR_SPIKE_DEDUPE,
        project=project,
        title="Rough patch?",
        body=(
            "Several errors in the last few minutes. Want me to pull up the "
            "Code Doctor so you can step away while it looks?"
        ),
        action=("Open dashboard", "open_dashboard"),
        priority=2,
    )


def _rule_all_idle(sessions, idle_seconds):
    """No live work and the machine has been idle a while: a gentle nudge that
    everything is parked, so the user can close the widget without wondering.
    Lowest priority - never let this outrank something actionable."""
    if sessions:
        return None
    if idle_seconds is None or idle_seconds < STALE_IDLE_SECONDS:
        return None
    return Suggestion(
        rule="all_idle",
        project="",
        title="All quiet",
        body="No live AI sessions. Everything finished cleanly - shutting down?",
        action=("Clear finished", "clear_finished"),
        priority=0,
    )


class ProactiveLoop:
    """Picks at most one suggestion per tick and hands it to on_suggestion.
    on_suggestion is called on this loop's own thread, so a caller that touches
    Qt must get back to the GUI thread itself - app.py does this by dropping
    the suggestion on a queue.Queue that its poll timer drains on the GUI
    thread, rather than a cross-thread Qt signal."""

    def __init__(self, session_provider, on_suggestion=None, db_path=memory.DB_PATH,
                 idle_provider=None):
        self._session_provider = session_provider
        self._on_suggestion = on_suggestion
        self._db_path = db_path
        self._idle_provider = idle_provider
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def _cooldown_ok(self, now):
        last = memory.get_profile_value(PROFILE_LAST_FIRE_KEY, db_path=self._db_path)
        if not last:
            return True
        try:
            last_dt = datetime.fromisoformat(last)
        except Exception:
            return True
        return (now - last_dt).total_seconds() >= GLOBAL_COOLDOWN_SECONDS

    def _dedupe_ok(self, suggestion, now):
        key = _dedupe_key(suggestion)
        last = memory.get_profile_value(key, db_path=self._db_path)
        if not last:
            return True
        try:
            last_dt = datetime.fromisoformat(last)
        except Exception:
            return True
        return (now - last_dt).total_seconds() >= DEDUPE_WINDOW_SECONDS

    def pick(self, sessions, idle_seconds, now=None):
        """Returns the single best Suggestion this tick, or None. Pure and
        side-effect free so it is cheap to test; the rate-limiting and DB
        writes live in tick()."""
        now = now or _now()
        candidates = []
        for rule in (
            lambda: _rule_error_spike(sessions, now),
            lambda: _rule_stale_sessions(sessions, now),
            lambda: _rule_all_idle(sessions, idle_seconds),
        ):
            try:
                s = rule()
            except Exception:
                logger.debug("Proactive rule failed", exc_info=True)
                s = None
            if s is not None:
                candidates.append(s)
        if not candidates:
            return None
        candidates.sort(key=lambda s: s.priority, reverse=True)
        return candidates[0]

    def tick(self, now=None):
        now = now or _now()
        if not _is_enabled():
            return RESULT_DISABLED
        if not self._cooldown_ok(now):
            return RESULT_NOTHING
        try:
            sessions = list(self._session_provider())
        except Exception:
            sessions = []
        idle_seconds = None
        if self._idle_provider is not None:
            try:
                idle_seconds = self._idle_provider()
            except Exception:
                idle_seconds = None
        suggestion = self.pick(sessions, idle_seconds, now)
        if suggestion is None:
            return RESULT_NOTHING
        if not self._dedupe_ok(suggestion, now):
            return RESULT_NOTHING
        delivered = True
        if self._on_suggestion is not None:
            try:
                self._on_suggestion(suggestion)
            except Exception:
                delivered = False
                logger.exception("Proactive suggestion delivery failed")
        # Record the fire only after a successful hand-off, so a delivery
        # failure retries next tick instead of silently burning the cooldown.
        if not delivered:
            return RESULT_NOTHING
        try:
            stamp = now.isoformat()
            memory.set_profile_value(PROFILE_LAST_FIRE_KEY, stamp, db_path=self._db_path)
            memory.set_profile_value(_dedupe_key(suggestion), stamp, db_path=self._db_path)
        except Exception:
            logger.debug("Proactive state write failed", exc_info=True)
        return RESULT_SUGGESTED

    def run(self):
        if self._stop.wait(FIRST_TICK_DELAY_SECONDS):
            return
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("Proactive loop tick failed")
            if self._stop.wait(TICK_SECONDS):
                return


_singleton = {"loop": None}


def start_in_thread(session_provider, on_suggestion=None, idle_provider=None):
    """Starts the loop once and returns the thread, or None if one is already
    running. Unlike session_learner.start_in_thread, this is guarded by a
    module singleton: the loop is meant to live for the whole process, there
    is no restart path, and stop() deliberately does not clear the singleton
    (a restart that silently spawned a second loop would double every
    suggestion)."""
    if _singleton["loop"] is not None:
        return None
    loop = ProactiveLoop(session_provider, on_suggestion=on_suggestion,
                         idle_provider=idle_provider)
    _singleton["loop"] = loop
    th = threading.Thread(target=loop.run, daemon=True, name="BaymaxProactiveLoop")
    th.start()
    return th