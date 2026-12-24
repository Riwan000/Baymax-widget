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
import textwrap

import pytest

from companion.dashboard import app_window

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
        if path == "rafiq://console":  # the way back: a link, which loads nothing
            continue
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


def test_every_poll_looks_for_something_to_celebrate():
    # What it then does is tested in tests/js; nothing there runs main.js.
    source = (WORLD / "main.js").read_text(encoding="utf-8")
    shown = source[source.index("  function show(model)"):source.index("  let timer = 0;")]
    assert "celebrate(model);" in shown and "showCard();" in shown
    assert "cheer(project);\n    remember({ [project.id]: project.stage.id });" in source.replace("\r\n", "\n")


# Ends the process on the spot. os._exit() still lets Windows shut the browser
# engine down, which now and then never returned: the test had long passed, and
# failed on its time limit.
END_NOW = (
    "\nsys.stdout.flush()\n"
    "import ctypes\n"
    "ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)\n"
)


def in_a_window(code, **env):
    """Runs `code` with a MissionControlWindow called `window`, in a process of
    its own: Qt allows one QApplication, and reads the flags only once."""
    setup = (
        "import os, sys\n"
        "from companion.dashboard import app_window as a\n"
        "app = a.QApplication(sys.argv)\n"
        "opened = []\n"
        "a.PageView.open = lambda self: opened.append(self._url.path())\n"
        "a.apply_window_taskbar_identity = lambda *args, **kwargs: None\n"
        "window = a.MissionControlWindow(1)\n"
    )
    clean = {k: v for k, v in os.environ.items() if k != "QTWEBENGINE_CHROMIUM_FLAGS"}
    result = subprocess.run(
        [sys.executable, "-c", setup + code + END_NOW], cwd=ROOT,
        env={**clean, "QT_QPA_PLATFORM": "offscreen", **env}, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.split("\n")


def test_the_world_opens_inside_the_console_window():
    lines = in_a_window(
        "print(opened, window._stack.count())\n"
        "console = window._stack.currentWidget()\n"
        "for name in ('world', 'console', 'world'):\n"
        "    window.show_page(name)\n"
        "    print(name, window._stack.currentWidget() is console, window._stack.count())\n"
        "print(opened)"
    )
    # The World costs nothing until it is wanted, and then is loaded only once.
    assert lines[:5] == [
        "['/'] 1", "world False 2", "console True 2", "world False 2", "['/', '/world']",
    ]


UPDATE_SETUP = (
    "import time\n"
    "a.permission_is_pending = lambda: False\n"
    "def wait():\n"
    "    end = time.time() + 10\n"
    "    while window._is_updating and time.time() < end: app.processEvents()\n"
)


def test_updating_the_service_reloads_both_pages():
    lines = in_a_window(
        UPDATE_SETUP + "a.restart_stale_daemon = lambda port: opened.append('restarted') or True\n"
        "window.show_page('world')\n"
        "window.update_service()\n"
        "wait()\n"
        "print(opened, window._notice)"
    )
    assert lines[0] == "['/', '/world', 'restarted', '/', '/world'] None"


def test_an_outdated_service_is_replaced_without_a_click():
    lines = in_a_window(
        UPDATE_SETUP + "a.restart_stale_daemon = lambda port: opened.append('restarted') or True\n"
        "opened.clear()\n"
        "window = a.MissionControlWindow(1, stale=True)\n"
        "wait()\n"
        "print(opened)"
    )
    assert lines[0] == "['restarted', '/']"


def test_a_failed_update_is_shown_and_not_repeated():
    lines = in_a_window(
        UPDATE_SETUP + "def fail(port): opened.append('restarted'); raise OSError('no')\n"
        "a.restart_stale_daemon = fail\n"
        "window.update_service()\n"
        "wait()\n"
        "window.show_page('world')\n"
        "print(opened, window._notice == a.UPDATE_FAILED_HTML)"
    )
    assert lines[0] == "['/', 'restarted'] True"


def test_an_update_waits_for_a_pending_permission_request():
    lines = in_a_window(
        UPDATE_SETUP + "a.PENDING_CHECK_MS = 10\n"
        "answers = [True, True, False]\n"
        "a.permission_is_pending = lambda: answers.pop(0)\n"
        "a.restart_stale_daemon = lambda port: opened.append(len(answers)) or True\n"
        "window.update_service()\n"
        "print(opened, window._notice == a.WAITING_HTML)\n"
        "wait()\n"
        "print(opened)\n"
        "a.permission_is_pending = lambda: True\n"
        "a.MAX_PENDING_WAIT_SECONDS = 0\n"
        "window.update_service()\n"
        "wait()\n"
        "print(opened)"
    )
    # The last one: a request left behind by a crashed hook doesn't block forever.
    assert lines[:3] == ["['/'] True", "['/', 0, '/']", "['/', 0, '/', 0, '/']"]


def test_the_links_between_the_pages_stay_in_the_window():
    lines = in_a_window(
        "shown = []\n"
        "window.show_page = shown.append\n"
        "page = window._stack.currentWidget().page()\n"
        "link = a.QWebEnginePage.NavigationType.NavigationTypeLinkClicked\n"
        "print([page.acceptNavigationRequest(a.QUrl(u), link, True) for u in ('rafiq://world', 'rafiq://console')])\n"
        "app.processEvents()\n"
        "print(shown)"
    )
    assert lines[:2] == ["[False, False]", "['world', 'console']"]
    assert 'href="rafiq://console"' in (WORLD / "index.html").read_text(encoding="utf-8")
    assert 'href="rafiq://world"' in (WORLD.parent / "index.html").read_text(encoding="utf-8")


def test_a_link_to_the_other_page_leaves_this_one_standing():
    lines = in_a_window(textwrap.dedent("""
        import time
        view = window._stack.currentWidget()
        finished = []
        view.loadFinished.connect(finished.append)

        def wait(done):
            end = time.time() + 20
            while not done() and time.time() < end:
                app.processEvents()

        view.setHtml("<title>mine</title><a href='rafiq://world'>x</a>", a.QUrl("http://127.0.0.1:1/"))
        wait(lambda: finished and view.title() == "mine")
        view.page().runJavaScript("document.querySelector('a').click()")
        # Qt calls the refused link a failed load, which is what misled us.
        wait(lambda: len(finished) > 1)
        end = time.time() + 0.5
        wait(lambda: time.time() > end)
        print(finished, view.title(), view._is_placeholder, view._retry.isActive())
    """))
    assert lines[0] == "[True, False] mine False False"


def test_the_window_keeps_trying_until_the_service_answers():
    lines = in_a_window(
        "import time\n"
        "from types import SimpleNamespace\n"
        "status = a.QWebEngineLoadingInfo.LoadStatus\n"
        "view = window._stack.currentWidget()\n"
        "report = lambda s: view._on_loading_changed(SimpleNamespace(status=lambda: s))\n"
        "report(status.LoadFailedStatus)\n"
        "print(view._is_placeholder, view._retry.isActive())\n"
        "report(status.LoadSucceededStatus)\n"
        "print(view._retry.isActive())\n"
        "view._is_placeholder = False\n"
        "report(status.LoadSucceededStatus)\n"
        "print(view._retry.isActive())"
    )
    assert lines[:3] == ["True True", "True", "False"]


def test_a_world_that_cannot_load_still_leads_back_to_the_console():
    lines = in_a_window(textwrap.dedent("""
        shown = []
        a.PageView.setHtml = lambda self, html, url: shown.append(html)
        window.show_page("world")
        for name in ("console", "world"):
            window._views[name].show_offline()
        print(["rafiq://console" in html for html in shown], ["<title>Workspace Console<" in html for html in shown])
    """))
    assert lines[0] == "[False, True] [True, True]"


def test_a_slow_page_is_not_started_over():
    lines = in_a_window(textwrap.dedent("""
        from types import SimpleNamespace
        view = window._stack.currentWidget()
        for loading in (True, False):
            opened.clear()
            view.page = lambda: SimpleNamespace(isLoading=lambda: loading)
            view._try_again()
            print(opened)
    """))
    assert lines[:2] == ["[]", "['/']"]


def test_the_window_keeps_gpu_compositing_unless_told_otherwise():
    # The World runs at about 5 fps without it.
    show = "print(os.environ['QTWEBENGINE_CHROMIUM_FLAGS'])"
    assert in_a_window(show)[0] == "--disable-features=CalculateNativeWinOcclusion"
    assert in_a_window(show, QTWEBENGINE_CHROMIUM_FLAGS="--custom")[0] == "--custom"
    # Left behind by a window from before the change, not chosen by anyone.
    inherited = in_a_window(show, QTWEBENGINE_CHROMIUM_FLAGS=app_window.OLD_DEFAULT_FLAGS)
    assert inherited[0] == "--disable-features=CalculateNativeWinOcclusion"


def test_nothing_under_a_page_is_black():
    # What flashed while maximising, and only on the real screen.
    lines = in_a_window(
        "from PySide6.QtQuickWidgets import QQuickWidget\n"
        "window.show()\n"
        "view = window._stack.currentWidget()\n"
        "view.setHtml('<p>x</p>')\n"
        "import time; end = time.time() + 20\n"
        "while time.time() < end and view.page().isLoading() or not view.findChildren(QQuickWidget): app.processEvents()\n"
        "app.processEvents()\n"
        "print(len(view.findChildren(QQuickWidget)) > 0, {q.quickWindow().color().name() for q in view.findChildren(QQuickWidget)})\n"
        "print(view.page().backgroundColor().name())"
    )
    assert lines[:2] == ["True {'#061a14'}", "#061a14"]


def test_label_text_sits_on_whole_pixels():
    source = (WORLD / "labels.js").read_text(encoding="utf-8")
    assert re.search(r"translate\(\$\{left\}px, \$\{top\}px\)", source)
    assert source.count("= wholePixels(") == 2


def test_the_world_is_unloaded_after_a_while_out_of_sight_and_the_console_never():
    lines = in_a_window(
        "a.UNLOAD_AFTER_MS = 50\n"
        "window.show()\n"
        "window.show_page('world')\n"
        "world, console = window._views['world'], window._views['console']\n"
        "from PySide6.QtCore import QEventLoop\n"
        "def wait(ms):\n"
        "    loop = QEventLoop(); a.QTimer.singleShot(ms, loop.quit); loop.exec()\n"
        "wait(300)\n"
        "print(world.page().lifecycleState().name)\n"
        "window.show_page('console')\n"
        "wait(20); print(world.page().lifecycleState().name)\n"
        "wait(500); print(world.page().lifecycleState().name)\n"
        "window.show_page('world')\n"
        "wait(300); print(world.page().lifecycleState().name, console.page().lifecycleState().name)\n"
    )
    assert lines[:4] == ["Active", "Active", "Discarded", "Active Active"]


def test_an_unloaded_world_stays_unloaded_until_it_is_shown():
    # Restarting Rafiq loads every page again. Doing that to the unloaded World
    # woke it with no width, so its agents panel was gone when it was shown.
    lines = in_a_window(textwrap.dedent("""
        import importlib.util
        from PySide6.QtCore import QEventLoop
        def wait(ms):
            loop = QEventLoop(); a.QTimer.singleShot(ms, loop.quit); loop.exec()
        spec = importlib.util.spec_from_file_location("fresh_app_window", a.__file__)
        fresh = importlib.util.module_from_spec(spec); spec.loader.exec_module(fresh)
        a.PageView.open = lambda self: fresh.PageView.open(self)
        loads = []
        a.PageView.load = lambda self, url: loads.append((url.path(), self.width() > 760))
        a.UNLOAD_AFTER_MS = 50
        window.show()
        window.show_page("world")
        world = window._views["world"]
        wait(300)
        window.show_page("console")
        wait(500)
        loads.clear()
        window._show_notice("<p>updating</p>")
        window._on_restart_done(True)
        world._try_again()
        wait(300)
        print(world.page().lifecycleState().name, loads)
        loads.clear()
        window.show_page("world")
        wait(300)
        print(world.page().lifecycleState().name, loads)
        window.show_page("console")
        wait(500)
        print(world.page().lifecycleState().name)
        notices = []
        a.PageView.setHtml = lambda self, html, url: notices.append((url.path(), html))
        window._show_notice("later")
        print(notices)
        window.show_page("world")
        wait(300)
        print(notices[1:])
    """))
    assert lines[0] == "Discarded [('/', True)]"
    assert lines[1] == "Active [('/world', True)]"
    assert lines[2] == "Discarded"
    assert lines[3] == "[('/', 'later')]"
    assert lines[4] == "[('/world', 'later')]"


def test_every_shape_the_page_asks_for_is_there():
    source = (WORLD / "island.js").read_text(encoding="utf-8")
    sizes = re.findall(r'\["(\w+)", \d+\]', source)
    assert sizes == ["small", "medium", "large"]
    for name in [*(f"island-{size}" for size in sizes), "islets"]:
        assert (WORLD / f"{name}.glb").read_bytes()[:4] == b"glTF", name
