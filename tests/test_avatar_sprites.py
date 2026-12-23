"""Tests for the pre-rendered 3D Rafiq: the frame pack and the clip director."""

import zipfile
import zlib

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

import ui.avatar_window as avatar_window
from ui.avatar_sprites import (
    ALERT_TICKS,
    DOCKED_SCALE,
    PACK_PATH,
    REQUIRED_CLIPS,
    STROLL_TICKS,
    SpriteDirector,
    SpritePack,
    TYPE_TICKS,
    load_pack,
)

COUNTS = {"Idle": 48, "Walk": 18, "Working": 30, "Sleep": 16, "Wave": 36, "Turn": 5,
          "Transform": 55, "Hover": 24, "Alert": 36, "HoverTurn": 5,
          "Dock": 1, "DockSleep": 16}


@pytest.fixture(scope="session")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def avatar(qapp):
    win = avatar_window.AvatarWindow()
    win._anim_timer.stop()
    yield win
    win.close()
    win.deleteLater()
    QApplication.processEvents()


def _run(director, state, ticks, direction=1, progress=0.0):
    seen = []
    for _ in range(ticks):
        director.advance(state, direction, progress)
        assert 0 <= director.index < COUNTS[director.clip], (director.clip, director.index)
        seen.append(director.clip)
    return seen


def _order(seen):
    return [clip for i, clip in enumerate(seen) if i == 0 or seen[i - 1] != clip]


class TestDirector:
    def test_turns_side_on_before_walking(self):
        assert _order(_run(SpriteDirector(COUNTS), "waddling", 60)) == ["Turn", "Walk"]

    def test_does_not_travel_while_turning(self):
        director = SpriteDirector(COUNTS)
        _run(director, "waddling", 3)
        assert director.moving is False
        _run(director, "waddling", 30)
        assert director.moving is True

    def test_walking_back_turns_through_the_front_and_mirrors(self):
        director = SpriteDirector(COUNTS)
        _run(director, "waddling", 30, direction=1)
        assert director.mirrored is False
        assert _order(_run(director, "waddling", 60, direction=-1)) == ["Turn", "Walk"]
        assert director.mirrored is True

    def test_permission_suits_up_then_waves_then_flies(self):
        director = SpriteDirector(COUNTS)
        _run(director, "waddling", 30)
        assert _order(_run(director, "permission", 260)) == ["Turn", "Transform", "Alert", "HoverTurn", "Hover"]
        assert director.suit_share == 1.0
        assert director.airborne == 1.0

    def test_suit_comes_off_before_he_walks_again(self):
        director = SpriteDirector(COUNTS)
        _run(director, "permission", 80 + ALERT_TICKS + 30)
        assert director.clip == "Hover"
        assert _order(_run(director, "waddling", 150)) == ["HoverTurn", "Transform", "Turn", "Walk"]
        assert director.suit == 0

    def test_answering_mid_suit_up_reverses_from_there(self):
        director = SpriteDirector(COUNTS)
        _run(director, "permission", 20)
        halfway = director.suit
        assert 0 < halfway < COUNTS["Transform"] - 1
        director.advance("working", 1, 0.0)
        assert director.clip == "Transform"
        assert director.suit == halfway - 1

    def test_working_alternates_typing_and_strolling(self):
        director = SpriteDirector(COUNTS)
        seen = _run(director, "working", TYPE_TICKS + STROLL_TICKS + 60)
        assert _order(seen) == ["Working", "Turn", "Walk", "Turn", "Working"]
        assert seen.count("Walk") == STROLL_TICKS

    def test_new_work_starts_with_typing(self):
        director = SpriteDirector(COUNTS)
        _run(director, "working", TYPE_TICKS + 60)
        assert director.clip == "Walk"
        _run(director, "waddling", 5)
        assert _order(_run(director, "working", 60))[-1] == "Working"

    def test_working_faces_you_and_stands_still(self):
        director = SpriteDirector(COUNTS)
        _run(director, "waddling", 30)
        assert _order(_run(director, "working", 60)) == ["Turn", "Working"]
        assert director.moving is False

    def test_wakes_small_and_ends_full_size(self):
        director = SpriteDirector(COUNTS)
        director.advance("inflating_out", 1, 0.0)
        assert director.scale == pytest.approx(DOCKED_SCALE)
        director.advance("inflating_out", 1, 1.0)
        assert (director.clip, director.scale) == ("Wave", 1.0)

    def test_swaps_between_standing_and_seated_at_the_pod(self):
        director = SpriteDirector(COUNTS)
        _run(director, "deflating_in", 20, progress=0.5)
        assert director.seated == 0.0
        director.advance("deflating_in", 1, 0.9)
        assert 0.0 < director.seated < 1.0
        director.advance("in_box_sleeping", 1, 1.0)
        assert director.seated == 1.0
        director.advance("inflating_out", 1, 0.5)
        assert director.seated == 0.0

    def test_woken_before_sitting_down_does_not_jump(self):
        director = SpriteDirector(COUNTS)
        _run(director, "deflating_in", 20, progress=0.3)
        scale = director.scale
        director.advance("inflating_out", 1, 0.0)
        assert director.seated == 0.0
        assert director.scale == pytest.approx(scale)

    def test_still_picture_shows_the_settled_pose(self):
        director = SpriteDirector(COUNTS)
        director.ensure_started("permission", 0.0)
        assert director.clip == "Alert"


class TestPack:
    def test_every_frame_in_the_shipped_pack_decodes(self, qapp):
        pack = SpritePack()
        assert {name: pack.count(name) for name in REQUIRED_CLIPS} == COUNTS
        for clip in REQUIRED_CLIPS:
            for index in range(pack.count(clip)):
                assert not pack.pixmap(clip, index, 1.0, 1.0).isNull()

    def test_missing_pack_returns_none(self, tmp_path):
        assert load_pack(tmp_path / "nope.zip") is None

    def test_damaged_pack_returns_none(self, tmp_path):
        broken = tmp_path / "broken.zip"
        broken.write_bytes(PACK_PATH.read_bytes()[:5000])
        assert load_pack(broken) is None

    def test_incomplete_pack_returns_none(self, tmp_path):
        partial = tmp_path / "partial.zip"
        with zipfile.ZipFile(partial, "w") as pack:
            pack.writestr("manifest.json", '{"pixels_per_unit": 9, "clips": {}}')
        assert load_pack(partial) is None


def _paint(avatar):
    pixmap = QPixmap(avatar.size())
    pixmap.fill(Qt.transparent)
    avatar.render(pixmap)
    return pixmap.toImage()


def _rows_with_paint(image):
    return [y for y in range(image.height()) if any(image.pixelColor(x, y).alpha() > 40 for x in range(image.width()))]


class TestPackOnDisk:
    def test_replacing_the_file_does_not_affect_a_loaded_pack(self, qapp, tmp_path):
        path = tmp_path / "pack.zip"
        path.write_bytes(PACK_PATH.read_bytes())
        pack = SpritePack(path)
        path.write_bytes(b"garbage")
        assert not pack.pixmap("Alert", 3, 2.4, 1.0).isNull()


class TestInTheWindow:
    @pytest.mark.parametrize("state", ["in_box_sleeping", "waddling", "working", "permission"])
    def test_he_fits_under_his_bubble(self, avatar, state):
        """Nothing he does may be cut off by the window or run into the bubble."""
        avatar._bubble_visible = False
        avatar._state = state
        for _ in range(330):
            avatar._director.advance(state, 1, 0.0)
            if avatar._director._ticks % 4:
                continue
            rows = _rows_with_paint(_paint(avatar))
            bubble_bottom = avatar._bubble_y() + 28
            assert rows[0] >= bubble_bottom, (avatar._director.clip, avatar._director.index)

    @pytest.mark.parametrize("error", [ValueError, KeyError, OSError, EOFError, zipfile.BadZipFile, zlib.error])
    def test_broken_frame_switches_to_the_2d_drawing(self, avatar, monkeypatch, error):
        def explode(*_args):
            raise error("bad frame")

        monkeypatch.setattr(avatar._sprites, "pixmap", explode)
        avatar._state = "working"
        _paint(avatar)
        assert avatar._sprites is None
        assert _rows_with_paint(_paint(avatar))

    def test_naps_at_the_clip_rate_from_launch_and_while_dragged(self, avatar):
        avatar.show()
        assert avatar._state == "in_box_sleeping"
        assert avatar._anim_timer.interval() == avatar_window.SPRITE_SLEEP_INTERVAL_MS
        avatar._is_dragging = True
        avatar._sync_anim_timer()
        assert avatar._anim_timer.interval() == avatar_window.SPRITE_SLEEP_INTERVAL_MS

    def test_2d_nap_slows_down_after_a_broken_frame(self, avatar, monkeypatch):
        def explode(*_args):
            raise ValueError("bad frame")

        avatar.show()
        avatar._transition_prog = 1.0
        monkeypatch.setattr(avatar._sprites, "pixmap", explode)
        _paint(avatar)
        assert avatar._anim_timer.interval() == avatar_window.SLEEP_INTERVAL_MS

    def test_stays_put_while_suiting_up_then_flies(self, avatar):
        avatar._state = "permission"
        avatar._screen_x = start = 300.0
        avatar._max_x = 5000
        for _ in range(60):
            avatar._tick()
        assert avatar._screen_x == start
        for _ in range(ALERT_TICKS + 60):
            avatar._tick()
        assert avatar._screen_x > start

    def test_walks_along_the_taskbar_while_working(self, avatar):
        avatar._state = "working"
        avatar._dir = 1
        avatar._screen_x = start = float(avatar._min_x + 20)
        for _ in range(TYPE_TICKS):
            avatar._tick()
        assert avatar._screen_x == start
        for _ in range(STROLL_TICKS):
            avatar._tick()
        assert avatar._screen_x > start + 200

    def test_walks_home_and_docks(self, avatar):
        avatar._state = "walking_to_box"
        avatar._screen_x = avatar._home_x + 60
        for _ in range(300):
            avatar._tick()
        assert avatar._state == "in_box_sleeping"
        assert avatar._director.clip == "DockSleep"
        assert avatar._director.seated == 1.0

    def test_does_not_repaint_when_only_the_position_changed(self, avatar):
        avatar._state = "waddling"
        for _ in range(40):
            avatar._tick()
        before = avatar._sprite_render_sig()
        avatar._screen_x += 25
        assert avatar._sprite_render_sig() == before
