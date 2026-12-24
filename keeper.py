"""Keeps Rafiq on the desktop until he is switched off in the Console.

Starts the widget whenever none is running, and swaps in a new one when the
code changes. The new one is started next to the old one and only takes its
place once it has loaded (see handover.py), so an update that can't start
leaves the old one walking.

The widget starts this process and restarts it if it dies; this process does
the same for the widget."""

import logging
import subprocess
import sys
import time

import widget_control as control
from logging_setup import LOG_PATH, configure_logging

logger = logging.getLogger("rafiq.keeper")
# Not rafiq.log: Windows can't rotate a file that the widget has open.
KEEPER_LOG_PATH = LOG_PATH.with_name("keeper.log")

TICK_SECONDS = 1
# Saving several files of one change takes a moment; a widget started from half
# of them would only fail.
SETTLE_SECONDS = 3
START_TIMEOUT_SECONDS = 60
# A widget that lived this long wasn't broken, so its end doesn't count
# towards the growing pause between starts.
HEALTHY_SECONDS = 60
RETRY_DELAYS = (0, 2, 5, 15, 30)
TAKEOVER_RETRY_SECONDS = 10
TAKE_BACK_SECONDS = 3
CHECK_TIMEOUT_SECONDS = 20


class Keeper:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._child = None
        self._child_started = 0
        self._is_takeover = False
        self._replaced_pid = None
        self._failures = 0
        self._next_start = 0
        self._snapshot = None
        self._changed_at = 0
        self._stamp = None
        self._failed_stamp = None

    def tick(self):
        if self._child is not None:
            self._check_child()
        if not control.widget_is_running():
            if self._child is None and self._clock() >= self._next_start:
                self._start()
        elif self._child is None or not self._is_takeover:
            self._update_if_changed()

    def _start(self, *args):
        self._is_takeover = bool(args)
        self._replaced_pid = control.lock_owner() if args else None
        self._child = control.spawn(control.APP_PATH, *args)
        self._child_started = self._clock()
        logger.info("Started widget %s, pid %s", " ".join(args), self._child.pid)

    def _check_child(self):
        age = self._clock() - self._child_started
        code = self._child.poll()
        if code is None:
            if self._is_takeover:
                # Not by comparing stamps: a file saved while it loads gives it
                # another one, and the healthy new widget was killed as late.
                if control.running_widget().get("pid", self._replaced_pid) != self._replaced_pid:
                    logger.info("The new version took over")
                    self._is_takeover = False
                elif age > START_TIMEOUT_SECONDS and control.lock_owner() == self._replaced_pid:
                    logger.error("The new version didn't start in time; keeping the old one")
                    self._child.kill()
                    self._child = None
                    self._is_takeover = False
                    self._failed_stamp = self._stamp
            elif age > START_TIMEOUT_SECONDS and not control.widget_is_running():
                logger.error("The widget hangs while starting; ending it")
                self._child.kill()
            return

        self._child = None
        if self._is_takeover:
            self._is_takeover = False
            if code in (control.EXIT_BUSY, control.EXIT_NO_ANSWER):
                self._next_start = self._clock() + TAKEOVER_RETRY_SECONDS
            else:
                logger.error("The new version failed with code %s; keeping the old one", code)
                self._failed_stamp = self._stamp
                # It may have had the lock. The old one takes that back by itself.
                self._next_start = self._clock() + TAKE_BACK_SECONDS
            return
        self._failures = 0 if age >= HEALTHY_SECONDS else self._failures + 1
        delay = RETRY_DELAYS[min(self._failures, len(RETRY_DELAYS) - 1)]
        self._next_start = self._clock() + delay
        logger.warning("The widget ended with code %s after %ds; next start in %ds", code, age, delay)

    def _update_if_changed(self):
        now = self._clock()
        snapshot = control.source_snapshot()
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            self._changed_at = now
            self._stamp = None
            return
        if now - self._changed_at < SETTLE_SECONDS or now < self._next_start:
            return
        if self._stamp is None:
            self._stamp = control.source_stamp()
        record = control.running_widget()
        running = record.get("stamp")
        # Without a record it is a widget from before this file existed, or one
        # that is still starting. Neither would answer a takeover.
        if not running or running == self._stamp or self._stamp == self._failed_stamp:
            return
        if record.get("busy"):
            return
        logger.info("The code changed; starting the new version")
        self._start("--takeover")


def own_code():
    """The keeper's source, or None while it isn't valid Python."""
    try:
        parts = [p.read_bytes() for p in (control.KEEPER_PATH, control.WIDGET_DIR / "widget_control.py")]
        for part in parts:
            compile(part, "keeper", "exec")
    except (OSError, SyntaxError, ValueError):
        return None
    return parts


def new_keeper_loads():
    """Runs the new code up to its imports. Valid Python isn't enough: a keeper
    that can't start would leave nobody to bring back a crashed widget."""
    process = control.spawn(control.KEEPER_PATH, "--check")
    try:
        return process.wait(CHECK_TIMEOUT_SECONDS) == 0
    except subprocess.TimeoutExpired:
        process.kill()
        return False


def main():
    lock = control.acquire_keeper_lock()
    if lock is None:
        return
    configure_logging(KEEPER_LOG_PATH)
    logger.info("Keeper started")
    code = own_code()
    changed_at = None
    keeper = Keeper()
    while not control.is_off():
        try:
            keeper.tick()
        except Exception:
            # The one process nobody would notice missing right away.
            logger.exception("Keeper tick failed")
        current = own_code()
        if current is None or current == code:
            changed_at = None
        elif changed_at is None:
            changed_at = time.monotonic()
        elif time.monotonic() - changed_at >= SETTLE_SECONDS:
            if not new_keeper_loads():
                logger.error("The new keeper doesn't start; keeping this one")
                code, changed_at = current, None
                continue
            logger.info("The keeper itself changed; starting the new one")
            lock.close()
            control.spawn(control.KEEPER_PATH)
            return
        time.sleep(TICK_SECONDS)
    logger.info("Rafiq was switched off; keeper stops")


if __name__ == "__main__" and "--check" not in sys.argv[1:]:
    main()
