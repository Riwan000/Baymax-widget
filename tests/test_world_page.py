"""The World page and window, as far as they can be checked without showing one.

tests/world_probe.py opens the real page; it is run by hand because this suite
promises that no window appears.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from companion.dashboard import app_window
from companion.dashboard.icon import MISSION_CONTROL_APP_ID, WORLD_APP_ID

ROOT = Path(__file__).resolve().parent.parent
WORLD = ROOT / "companion" / "dashboard" / "static" / "world"
OWN_MODULES = [p for p in WORLD.glob("*.js") if not p.name.startswith("three.")]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_layout_and_state_modules_pass_their_node_tests():
    result = subprocess.run(
        ["node", "--test", *map(str, sorted((ROOT / "tests" / "js").glob("*.test.mjs")))],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("module", OWN_MODULES, ids=lambda p: p.name)
def test_every_import_is_a_file_the_server_can_serve(module):
    # The page's CSP rules out import maps, so a bare "three" would load
    # nothing and leave a blank window.
    for target in re.findall(r'from "([^"]+)"', module.read_text(encoding="utf-8")):
        assert target.startswith("./"), target
        assert (WORLD / target[2:]).is_file(), target


def test_the_page_holds_nothing_its_csp_would_block():
    page = (WORLD / "index.html").read_text(encoding="utf-8")
    assert "__RAFIQ_TOKEN__" in page
    assert "<style" not in page
    assert not re.search(r"\son\w+=", page)
    for path in re.findall(r'(?:src|href)="([^"]+)"', page):
        assert path.startswith("/world/")
        assert (WORLD / path.removeprefix("/world/")).is_file(), path
    assert len(re.findall(r"<script", page)) == len(re.findall(r'<script type="module" src=', page))


def test_project_names_never_reach_the_page_as_markup():
    for module in OWN_MODULES:
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML", module.read_text(encoding="utf-8")), module.name


def test_the_webgl_canvas_is_never_put_on_the_page():
    # Shown directly it blinks, and only on the real screen, so nothing else
    # here would notice.
    source = (WORLD / "main.js").read_text(encoding="utf-8")
    assert not re.search(r"append\w*\(renderer\.domElement", source)
    assert "screen.show()" in source[source.index("renderer.render("):][:200]


def flags_in_world_window(**env):
    code = "import os; from companion.dashboard import world_window; print(os.environ['QTWEBENGINE_CHROMIUM_FLAGS'])"
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env={**os.environ, **env},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_world_window_drops_the_flags_it_inherits_from_mission_control():
    flags = flags_in_world_window(QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu-compositing")
    assert "--disable-gpu-compositing" not in flags
    assert "CalculateNativeWinOcclusion" in flags


def test_world_window_flags_can_be_overridden():
    assert flags_in_world_window(RAFIQ_WORLD_CHROMIUM_FLAGS="--custom") == "--custom"


def test_world_window_gives_back_the_flags_it_inherited():
    # The widget it can restart would otherwise pass World's flags on to the
    # next Mission Control, which only sets its own when none are present.
    code = (
        "import os; from companion.dashboard import world_window as w\n"
        "class View:\n"
        "    def page(self): return self\n"
        "    def setBackgroundColor(self, color): pass\n"
        "w.app_window.MissionControlWindow.__init__ = lambda self: setattr(self, 'view', View())\n"
        "window = w.WorldWindow.__new__(w.WorldWindow); w.WorldWindow.__init__(window)\n"
        "print(os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS'))"
    )
    env = {k: v for k, v in os.environ.items() if k != "QTWEBENGINE_CHROMIUM_FLAGS"}
    for inherited, expected in ((None, "None"), ("--mission-control", "--mission-control")):
        extra = {} if inherited is None else {"QTWEBENGINE_CHROMIUM_FLAGS": inherited}
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, env={**env, **extra},
            capture_output=True, text=True, timeout=60,
        )
        assert result.stdout.strip() == expected, result.stderr


def test_world_has_its_own_taskbar_identity():
    source = (ROOT / "companion" / "dashboard" / "world_window.py").read_text(encoding="utf-8")
    assert "APP_ID = WORLD_APP_ID" in source
    assert WORLD_APP_ID != MISSION_CONTROL_APP_ID


def test_open_world_starts_a_separate_process(monkeypatch):
    started = []
    monkeypatch.setattr(app_window.QProcess, "startDetached", lambda *args: started.append(args))
    app_window.open_world_window()
    (program, arguments), = started
    assert program == sys.executable
    assert Path(arguments[0]).name == "world_window.py"
    assert Path(arguments[0]).is_file()
