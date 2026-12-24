"""Keeping the widget on the desktop, and replacing it when the code changes."""

import os
import time

import pytest

import handover
import keeper as keeper_module
import widget_control as control
from hooks import antigravity_status, widget_status


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def control_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(control, "STATUS_DIR", tmp_path)
    return tmp_path


class FakeProcess:
    def __init__(self):
        self.pid = 4242
        self.code = None
        self.killed = False

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True
        self.code = 1


class World:
    """The desktop as the keeper sees it."""

    def __init__(self, monkeypatch):
        self.now = 1000.0
        self.is_running = False
        self.record = {}
        self.disk = "v1"
        self.started = []
        monkeypatch.setattr(control, "widget_is_running", lambda: self.is_running)
        monkeypatch.setattr(control, "running_widget", lambda: self.record if self.is_running else {})
        monkeypatch.setattr(control, "lock_owner", lambda: self.record.get("pid"))
        monkeypatch.setattr(control, "source_snapshot", lambda: (self.disk,))
        monkeypatch.setattr(control, "source_stamp", lambda: self.disk)
        monkeypatch.setattr(control, "spawn", self._spawn)
        self.keeper = keeper_module.Keeper(clock=lambda: self.now)

    def _spawn(self, script, *args):
        process = FakeProcess()
        self.started.append((args, process))
        return process

    def run(self, seconds):
        for _ in range(seconds):
            self.keeper.tick()
            self.now += 1

    def widget_runs(self, stamp="v1", busy=False):
        self.is_running = True
        self.record = {"pid": 1, "stamp": stamp, "busy": busy}


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


class TestKeeper:
    def test_starts_a_missing_widget_once_while_it_loads(self, world):
        world.run(10)
        assert [args for args, _ in world.started] == [()]

    def test_restarts_a_widget_that_crashed_after_a_long_life_at_once(self, world):
        world.run(1)
        world.widget_runs()
        world.run(120)
        world.is_running = False
        world.started[0][1].code = 1
        world.run(1)
        assert len(world.started) == 2

    def test_a_widget_that_keeps_crashing_is_started_less_and_less_often(self, world):
        for _ in range(100):
            world.run(1)
            world.started[-1][1].code = 1
        assert 3 < len(world.started) < 10

    def test_replaces_the_widget_once_the_files_settle(self, world):
        world.widget_runs("v1")
        world.run(10)
        assert world.started == []
        world.disk = "v2"
        world.run(3)
        assert world.started == []
        world.run(3)
        assert [args for args, _ in world.started] == [("--takeover",)]

    def test_a_broken_version_is_tried_once_until_the_code_changes_again(self, world):
        world.widget_runs("v1")
        world.disk = "v2"
        world.run(6)
        world.started[0][1].code = 1
        world.run(60)
        assert len(world.started) == 1
        world.disk = "v3"
        world.run(6)
        assert len(world.started) == 2

    def test_an_update_waits_while_the_widget_is_busy(self, world):
        world.widget_runs("v1", busy=True)
        world.disk = "v2"
        world.run(60)
        assert world.started == []
        world.record["busy"] = False
        world.run(1)
        assert len(world.started) == 1

    def test_a_refused_takeover_is_asked_for_again(self, world):
        world.widget_runs("v1")
        world.disk = "v2"
        world.run(6)
        world.started[0][1].code = control.EXIT_BUSY
        world.run(20)
        assert len(world.started) == 2

    def test_a_version_that_hangs_while_loading_is_ended(self, world):
        world.widget_runs("v1")
        world.disk = "v2"
        world.run(80)
        assert world.started[0][1].killed
        assert len(world.started) == 1

    def test_a_file_saved_while_the_new_version_loads_does_not_get_it_killed(self, world):
        world.widget_runs("v1")
        world.disk = "v2"
        world.run(5)
        world.disk = "v3"
        world.record = {"pid": 2, "stamp": "v3"}
        world.run(120)
        assert not world.started[0][1].killed
        assert len(world.started) == 1

    def test_the_old_widget_gets_time_to_take_the_lock_back(self, world):
        world.widget_runs("v1")
        world.disk = "v2"
        world.run(5)
        world.is_running = False
        world.started[0][1].code = 1
        world.run(2)
        world.is_running = True
        world.run(60)
        assert len(world.started) == 1

    def test_a_widget_without_a_record_is_left_alone(self, world):
        world.widget_runs(None)
        world.run(30)
        assert world.started == []


class TestControl:
    def test_off_lasts_until_turned_on(self, control_dir):
        control.turn_off()
        assert control.is_off()
        control.turn_on()
        assert not control.is_off()

    def test_only_one_keeper_gets_the_lock(self):
        first = control.acquire_keeper_lock()
        assert first is not None
        assert control.acquire_keeper_lock() is None
        first.close()
        second = control.acquire_keeper_lock()
        assert second is not None
        second.close()

    def test_a_qt_lock_counts_only_while_it_is_held(self, control_dir):
        from PySide6.QtCore import QLockFile

        path = control_dir / control.WIDGET_LOCK_NAME
        assert not control.widget_is_running()
        lock = QLockFile(str(path))
        assert lock.tryLock(0)
        control.write_json(control.RUNNING_NAME, {"pid": os.getpid(), "stamp": "a"})
        assert control.widget_is_running()
        assert control.running_widget()["stamp"] == "a"
        lock.unlock()
        # What a crash leaves: the file, naming a pid that is alive.
        path.write_text(f"{os.getpid()}\npython\n", encoding="utf-8")
        assert not control.widget_is_running()

    def test_a_record_of_an_earlier_widget_is_ignored(self, control_dir):
        (control_dir / control.WIDGET_LOCK_NAME).write_text("77\n", encoding="utf-8")
        control.write_json(control.RUNNING_NAME, {"pid": 76, "stamp": "a"})
        assert control.running_widget() == {}

    def test_ensure_keeper_respects_off_and_the_test_opt_out(self, monkeypatch):
        calls = []
        monkeypatch.setattr(control, "spawn", lambda *a: calls.append(a))
        assert not control.ensure_keeper()  # conftest sets WIDGET_NO_SPAWN
        monkeypatch.delenv(control.NO_SPAWN_ENV)
        control.turn_off()
        assert not control.ensure_keeper()
        (control.STATUS_DIR / control.OFF_NAME).unlink()
        assert control.ensure_keeper()
        assert len(calls) == 1

    def test_line_endings_and_touching_are_not_an_update(self, tmp_path, monkeypatch):
        root = tmp_path / "project"
        for folder in ("ui", "companion/data", "hooks"):
            (root / folder).mkdir(parents=True)
        monkeypatch.setattr(control, "WIDGET_DIR", root)
        code = root / "ui" / "a.py"
        code.write_bytes(b"x = 1\ny = 2\n")
        before = control.source_stamp()
        code.write_bytes(b"x = 1\r\ny = 2\r\n")
        (root / "companion" / "data" / "b.py").write_bytes(b"runtime")
        assert control.source_stamp() == before
        code.write_bytes(b"x = 2\n")
        assert control.source_stamp() != before

    @pytest.mark.parametrize("hook", [widget_status, antigravity_status])
    def test_hooks_do_not_start_him_while_he_is_off(self, hook, control_dir, monkeypatch):
        calls = []
        for name in ("WIDGET_PYTHONW", "WIDGET_APP"):
            target = control_dir / name
            target.write_text("", encoding="utf-8")
            monkeypatch.setattr(hook, name, target)
        monkeypatch.delenv("WIDGET_NO_SPAWN")
        monkeypatch.setattr(hook, "STATUS_DIR", control_dir)
        monkeypatch.setattr(hook.subprocess, "Popen", lambda *a, **k: calls.append(a))
        control.turn_off()
        hook.spawn_widget()
        assert calls == []
        (control_dir / control.OFF_NAME).unlink()
        hook.spawn_widget()
        assert len(calls) == 1


class FakeApp:
    def __init__(self):
        self.has_quit = False

    def quit(self):
        self.has_quit = True


class FakeLock:
    is_held = True

    def unlock(self):
        self.is_held = False

    def tryLock(self, _):
        self.is_held = True
        return True


class TestHandover:
    @pytest.fixture
    def running(self, qapp):
        self.app, self.lock, self.busy, self.let_go = FakeApp(), FakeLock(), False, 0
        self.taken_back = 0

        def let_go():
            self.let_go += 1

        def take_back():
            self.taken_back += 1

        return handover.HandoverResponder(
            self.app, self.lock, "v1", lambda: self.busy, lambda: {"avatar": {"x": 5}}, let_go,
            take_back,
        )

    def ask(self, pid=99, age=0):
        control.write_json(handover.REQUEST_NAME, {"pid": pid, "time": time.time() - age})

    def test_leaves_when_switched_off(self, running):
        running.check()
        assert not self.app.has_quit
        control.turn_off()
        running.check()
        assert self.app.has_quit

    def test_stays_on_screen_until_the_successor_is(self, running):
        self.ask()
        running.check()
        assert not self.lock.is_held and self.let_go == 1
        assert control.read_json(handover.STATE_NAME) == {"avatar": {"x": 5}}
        running.check()
        assert not self.app.has_quit
        (control.STATUS_DIR / control.WIDGET_LOCK_NAME).write_text("99\n", encoding="utf-8")
        control.write_json(control.RUNNING_NAME, {"pid": 99, "stamp": "v2"})
        running.check()
        assert self.app.has_quit

    def test_takes_everything_back_when_the_successor_dies(self, running, monkeypatch):
        self.ask()
        running.check()
        monkeypatch.setattr(control, "widget_is_running", lambda: True)
        running.check()
        assert not self.lock.is_held
        monkeypatch.setattr(control, "widget_is_running", lambda: False)
        running.check()
        assert self.lock.is_held and self.taken_back == 1 and not self.app.has_quit

    def test_refuses_and_says_so_while_busy(self, running):
        self.busy = True
        self.ask()
        running.check()
        assert self.lock.is_held
        assert control.read_json(handover.REPLY_NAME) == {"to": 99}
        assert control.read_json(control.RUNNING_NAME)["busy"] is True

    def test_an_old_request_is_ignored(self, running):
        self.ask(age=60)
        running.check()
        assert self.lock.is_held

    def test_the_new_widget_gives_up_without_an_answer(self, monkeypatch):
        monkeypatch.setattr(handover, "ANSWER_TIMEOUT_SECONDS", 0.2)

        class Held:
            def tryLock(self, _):
                return False

        with pytest.raises(SystemExit) as left:
            handover.request_takeover(Held())
        assert left.value.code == control.EXIT_NO_ANSWER
        assert not (control.STATUS_DIR / handover.REQUEST_NAME).exists()

    def test_counters_survive(self, qapp):
        from companion.focus_timer import get_focus_timer
        from companion.health.sensor import health_manager

        ergonomics, timer = health_manager.ergonomics, get_focus_timer()
        before = handover.collect_counters()
        try:
            ergonomics.water_count, timer.task_topic = 6, "ship it"
            saved = handover.collect_counters()
            ergonomics.water_count, timer.task_topic = 0, ""
            handover.restore_counters(saved)
            assert (ergonomics.water_count, timer.task_topic) == (6, "ship it")
            handover.restore_counters({"day": "2001-01-01", "ergonomics": {"water_count": 1}})
            assert ergonomics.water_count == 6
        finally:
            handover.restore_counters(before)


class TestAvatarPosition:
    def test_carries_on_where_he_was(self, qapp):
        from ui.avatar_window import AvatarWindow

        first, second = AvatarWindow(), AvatarWindow()
        first._state, first._screen_x, first._dir = "waddling", 300.0, -1
        second.restore_position(first.export_position())
        assert (second._state, second._screen_x, second._dir) == ("waddling", 300.0, -1)
        assert second.x() == 300
        second.restore_position({"state": "from the future"})
        assert second._state == "waddling"
        first.deleteLater()
        second.deleteLater()


class TestPowerSwitch:
    def test_switches_off_and_on(self):
        from fastapi.testclient import TestClient
        from companion.dashboard.server import create_app

        app = create_app(port=8642)
        client = TestClient(app, base_url="http://127.0.0.1:8642")
        assert client.post("/api/power", json={"on": False}).status_code == 401
        assert not control.is_off()
        client.headers["X-Rafiq-Token"] = app.state.token
        assert client.get("/api/power").json() == {"on": True}
        assert client.post("/api/power", json={"on": False}).json() == {"on": False}
        assert control.is_off()
        assert client.post("/api/power", json={"on": True}).json() == {"on": True}
        assert not control.is_off()
