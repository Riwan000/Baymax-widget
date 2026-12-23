"""Central logging for the widget process (app.py and its companion threads)."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys


LOG_PATH = Path(__file__).resolve().parent / "companion" / "outputs" / "rafiq.log"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# Marker attribute so a second configure_logging() call can recognise the
# handlers it installed and leave them alone instead of duplicating every line.
_HANDLER_TAG = "_rafiq_handler"


def configure_logging(log_path=None, level=logging.INFO):
    """Installs a rotating file handler (plus stderr when one exists) on the
    root logger. Idempotent. The widget normally runs under pythonw.exe where
    sys.stderr is None - a StreamHandler(None) would fall back to sys.stderr
    and raise on every emit, so a stream handler is only added for a real
    stream. Before this existed, every failure in app.py was swallowed by a
    bare `except Exception: pass` and left no trace."""
    root = logging.getLogger()
    if any(getattr(h, _HANDLER_TAG, False) for h in root.handlers):
        return

    path = Path(log_path) if log_path else LOG_PATH
    formatter = logging.Formatter(LOG_FORMAT)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
        )
    except OSError:
        # Read-only checkout or locked file: the widget matters more than its log.
        file_handler = None

    handlers = []
    if file_handler is not None:
        handlers.append(file_handler)
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))

    for handler in handlers:
        handler.setFormatter(formatter)
        setattr(handler, _HANDLER_TAG, True)
        root.addHandler(handler)
    root.setLevel(level)

    # Silence per-poll HTTP client and ASGI access logs that otherwise rotate
    # rafiq.log every few minutes and bury real startup errors.
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class RepeatFailureLogger:
    """Logs a recurring failure once, then stays quiet until it clears.
    The 2s poll in app.py calls health and OpenRouter checks every tick; a
    plain logger.exception() there writes a full traceback every 2 seconds
    while, say, the network is down, and rotation would push out every
    useful line within minutes. Failures are keyed by call site and
    deduplicated on exception type + message."""

    def __init__(self, logger):
        self._logger = logger
        self._last = {}

    def failure(self, key, exc):
        signature = (type(exc).__name__, str(exc))
        if self._last.get(key) == signature:
            return
        self._last[key] = signature
        self._logger.warning(
            "%s failed: %s: %s", key, signature[0], signature[1],
            exc_info=(type(exc), exc, exc.__traceback__),
        )

    def success(self, key):
        if self._last.pop(key, None) is not None:
            self._logger.info("%s recovered", key)
