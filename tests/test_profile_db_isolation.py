"""Guards against the profile database path being frozen at import time."""

import importlib
import inspect
from pathlib import Path

import pytest

from companion.brain import memory

DB_MODULES = (
    "companion.brain.memory",
    "companion.brain.knowledge",
    "companion.health.sensor",
    "companion.personal_os",
    "companion.proactive",
    "companion.session_learner",
    "companion.todo",
)


def _callables(module):
    for _, obj in inspect.getmembers(module):
        if getattr(obj, "__module__", None) != module.__name__:
            continue
        if inspect.isfunction(obj):
            yield obj
        elif inspect.isclass(obj):
            yield from (f for _, f in inspect.getmembers(obj, inspect.isfunction))


@pytest.mark.parametrize("module_name", DB_MODULES)
def test_no_function_freezes_the_database_path(module_name):
    frozen = [
        func.__qualname__
        for func in _callables(importlib.import_module(module_name))
        for name, param in inspect.signature(func).parameters.items()
        if name == "db_path" and isinstance(param.default, (str, Path))
    ]
    assert frozen == []


def test_default_path_follows_a_changed_db_path(tmp_path, monkeypatch):
    other = tmp_path / "other.db"
    monkeypatch.setattr(memory, "DB_PATH", other)
    memory.init_db()
    memory.log_health_vitals(fatigue_score=4)
    assert other.exists()
    assert memory.get_fatigue_history(limit=1, db_path=other)[0]["score"] == 4


def test_import_time_health_manager_uses_the_test_database():
    from companion.health.sensor import health_manager

    assert health_manager.ergonomics.db_path is None
