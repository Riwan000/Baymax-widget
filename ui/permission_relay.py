"""Qt bridge for permission_delivery: runs delivery off the GUI thread and
hands the result back ON the GUI thread.

deliver() can block for seconds (it waits for the Claude Code hook to pick
the answer up), which froze the widget when called from a click handler -
the old SendKeys path was worse, with a PowerShell CIM process walk; and its
worker-thread
callback must not touch widgets. A QObject living on the GUI thread whose
signal is emitted from the worker gets a queued connection automatically, so
the slot runs on the GUI thread.
"""

from PySide6.QtCore import QObject, Signal, Slot

import permission_delivery

# Relays must outlive the click handler that created them until the worker
# reports back; otherwise Python may collect the QObject mid-flight.
_in_flight = set()


class _Relay(QObject):
    # The slot is a bound method of this QObject (not a lambda) on purpose:
    # PySide only queues across threads when the receiver is a QObject with
    # GUI-thread affinity; a bare callable may run on the emitting thread.
    finished = Signal(object)

    def __init__(self, on_done):
        super().__init__()
        self._on_done = on_done
        self.finished.connect(self._deliver_result)

    @Slot(object)
    def _deliver_result(self, result):
        _in_flight.discard(self)
        self.deleteLater()
        try:
            self._on_done(result)
        except RuntimeError:
            # The widget that asked was destroyed while delivery ran.
            pass


def deliver_in_background(session, choice, on_done):
    """Delivers `choice` on a worker thread; calls on_done(DeliveryResult)
    on the GUI thread. Must be called from the GUI thread."""
    relay = _Relay(on_done)
    _in_flight.add(relay)
    permission_delivery.deliver_async(session, choice, relay.finished.emit)
    return relay
