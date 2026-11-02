"""Tests for logging_setup and the repeat-suppression helper used by the poll loop."""

import logging

import pytest

import logging_setup
from logging_setup import RepeatFailureLogger


@pytest.fixture
def clean_root():
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    root.handlers = []
    yield root
    for h in root.handlers:
        h.close()
    root.handlers = saved_handlers
    root.setLevel(saved_level)


def _tagged(root):
    return [h for h in root.handlers if getattr(h, logging_setup._HANDLER_TAG, False)]


def test_creates_file_handler_and_writes(clean_root, tmp_path):
    path = tmp_path / "out" / "baymax.log"
    logging_setup.configure_logging(log_path=path)
    logging.getLogger("baymax.test").warning("hello log")
    for h in clean_root.handlers:
        h.flush()
    assert "hello log" in path.read_text(encoding="utf-8")


def test_works_without_stderr(clean_root, tmp_path, monkeypatch):
    monkeypatch.setattr(logging_setup.sys, "stderr", None)
    logging_setup.configure_logging(log_path=tmp_path / "baymax.log")
    kinds = {type(h).__name__ for h in _tagged(clean_root)}
    assert kinds == {"RotatingFileHandler"}
    logging.getLogger("baymax.test").error("no stderr")  # must not raise


def test_idempotent(clean_root, tmp_path):
    logging_setup.configure_logging(log_path=tmp_path / "baymax.log")
    count = len(_tagged(clean_root))
    logging_setup.configure_logging(log_path=tmp_path / "baymax.log")
    assert len(_tagged(clean_root)) == count


def test_unwritable_path_does_not_raise(clean_root, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    logging_setup.configure_logging(log_path=blocker / "baymax.log")


class TestRepeatFailureLogger:
    def _boom(self, msg="boom"):
        try:
            raise ValueError(msg)
        except ValueError as exc:
            return exc

    def test_logs_first_failure_once(self, caplog):
        rf = RepeatFailureLogger(logging.getLogger("baymax.test"))
        with caplog.at_level(logging.WARNING, logger="baymax.test"):
            for _ in range(5):
                rf.failure("health", self._boom())
        assert len(caplog.records) == 1

    def test_different_message_logs_again(self, caplog):
        rf = RepeatFailureLogger(logging.getLogger("baymax.test"))
        with caplog.at_level(logging.WARNING, logger="baymax.test"):
            rf.failure("health", self._boom("a"))
            rf.failure("health", self._boom("b"))
        assert len(caplog.records) == 2

    def test_success_logs_recovery_then_rearms(self, caplog):
        rf = RepeatFailureLogger(logging.getLogger("baymax.test"))
        with caplog.at_level(logging.INFO, logger="baymax.test"):
            rf.failure("health", self._boom())
            rf.success("health")
            rf.success("health")  # no failure pending: silent
            rf.failure("health", self._boom())
        messages = [r.getMessage() for r in caplog.records]
        assert sum("recovered" in m for m in messages) == 1
        assert len(messages) == 3

    def test_keys_are_independent(self, caplog):
        rf = RepeatFailureLogger(logging.getLogger("baymax.test"))
        with caplog.at_level(logging.WARNING, logger="baymax.test"):
            rf.failure("health", self._boom())
            rf.failure("openrouter", self._boom())
        assert len(caplog.records) == 2
