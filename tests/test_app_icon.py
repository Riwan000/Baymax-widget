"""Tests for the procedurally generated app icon (companion/dashboard/icon.py).

The icon is written to disk once and then trusted, so the tests that matter are
about the *file contract* rather than the artwork: Windows picks a frame by the
size the ICO directory declares, and blits whatever the payload actually holds.
A writer that declares 16x16 over a 64x64 PNG therefore survives every
"does it look right in the test renderer" check while shipping a blurry icon.
"""

import os
import struct
import sys

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    # Pixmap rendering needs a QApplication, and Qt allows only one per
    # process, so reuse the session's if a module ran earlier.
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def icon_module(qapp):
    from companion.dashboard import icon

    return icon


def parse_ico(path):
    """Returns (declared_size, payload_size) per frame, decoded from the raw file."""
    data = path.read_bytes()
    reserved, typ, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, typ) == (0, 1)
    frames = []
    for i in range(count):
        w, h, _, _, _, _, size, off = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        declared = (w or 256, h or 256)
        payload = data[off : off + size]
        assert payload[:8] == b"\x89PNG\r\n\x1a\n"
        frames.append((declared, struct.unpack_from(">II", payload, 16)))
    return frames


class TestIcoFileGeometry:
    def test_frames_declare_their_real_pixel_size(self, icon_module, tmp_path, monkeypatch):
        target = tmp_path / "rafiq.ico"
        monkeypatch.setattr(icon_module, "ICON_PATH", target)

        icon_module.ensure_icon(force=True)

        frames = parse_ico(target)
        assert [declared[0] for declared, _ in frames] == list(icon_module.ICON_SIZES)
        for declared, payload in frames:
            assert declared == payload

    def test_oversized_frames_trigger_a_rebuild(self, icon_module, tmp_path, monkeypatch):
        """The regression: a frame count check accepts a file whose frames lie.

        This is how the 4x-payload icon shipped - seven frames were present, so
        the guard passed and the bad geometry was never regenerated.
        """
        target = tmp_path / "rafiq.ico"
        monkeypatch.setattr(icon_module, "ICON_PATH", target)
        icon_module.ensure_icon(force=True)

        # Same frame count, but each frame now claims a size its payload does
        # not have, which is what the old supersampling bug produced.
        data = bytearray(target.read_bytes())
        correct = data[:]
        _rewrite_declared_sizes(data)
        target.write_bytes(bytes(data))
        assert icon_module._ico_needs_rebuild(target) is True

        icon_module.ensure_icon()
        assert target.read_bytes() == correct

    def test_valid_file_is_not_rebuilt(self, icon_module, tmp_path, monkeypatch):
        target = tmp_path / "rafiq.ico"
        monkeypatch.setattr(icon_module, "ICON_PATH", target)
        icon_module.ensure_icon(force=True)
        before = target.read_bytes()
        monkeypatch.setattr(
            icon_module, "_supersampled_pixmap", _fail_if_called
        )
        assert icon_module.ensure_icon() == target
        assert target.read_bytes() == before

    def test_new_head_artwork_rebuilds_the_icon(self, icon_module, tmp_path, monkeypatch):
        from ui import avatar_portrait

        target = tmp_path / "rafiq.ico"
        monkeypatch.setattr(icon_module, "ICON_PATH", target)
        monkeypatch.setattr(icon_module, "HEAD_FACE_PATH", tmp_path / "head.png")
        icon_module.ensure_icon(force=True)
        built = target.read_bytes()
        target.write_bytes(built + b"stale")
        art_time = avatar_portrait.HEAD_ART_PATH.stat().st_mtime
        os.utime(target, (art_time - 10, art_time - 10))

        icon_module.ensure_icon()

        assert target.read_bytes() == built

    def test_truncated_file_is_rebuilt(self, icon_module, tmp_path, monkeypatch):
        target = tmp_path / "rafiq.ico"
        monkeypatch.setattr(icon_module, "ICON_PATH", target)
        icon_module.ensure_icon(force=True)
        target.write_bytes(target.read_bytes()[:40])
        assert icon_module._ico_needs_rebuild(target) is True


def _rewrite_declared_sizes(data):
    """Halves every frame's declared size, leaving the payloads untouched."""
    _, _, count = struct.unpack_from("<HHH", data, 0)
    for i in range(count):
        pos = 6 + 16 * i
        w, h = data[pos], data[pos + 1]
        data[pos] = max(1, (w or 256) // 2)
        data[pos + 1] = max(1, (h or 256) // 2)


def _fail_if_called(*_args, **_kwargs):
    raise AssertionError("a valid icon must not be re-rendered")


class TestQIconSizes:
    def test_icon_exposes_exactly_the_generated_sizes(self, icon_module, tmp_path, monkeypatch):
        target = tmp_path / "rafiq.ico"
        monkeypatch.setattr(icon_module, "ICON_PATH", target)

        sizes = {s.width() for s in icon_module.make_rafiq_icon().availableSizes()}
        assert sizes == set(icon_module.ICON_SIZES)


@pytest.mark.skipif(sys.platform != "win32", reason=".lnk shortcuts are Windows-only")
class TestShortcutIconRefresh:
    """A redesigned icon has to rewrite the shortcuts that cache it.

    Windows copies the icon bitmap into the .lnk when it is written and keeps
    showing that copy, so comparing only target/args/AUMID reported "already
    up to date" for a shortcut still holding the previous artwork - which is
    why a new rafiq.ico never reached the taskbar.
    """

    def _write(self, icon_module, tmp_path, icon_bytes):
        ico = tmp_path / "rafiq.ico"
        ico.write_bytes(icon_bytes)
        lnk = tmp_path / "Rafiq.lnk"
        icon_module.write_windows_shortcut(
            lnk,
            sys.executable,
            tmp_path / "app.py",
            tmp_path,
            ico,
            "Rafiq",
            "Rafiq.Test.App",
        )
        return ico, lnk

    def test_unchanged_icon_does_not_rewrite(self, icon_module, tmp_path):
        ico, lnk = self._write(icon_module, tmp_path, b"a" * 200)
        result = icon_module.write_windows_shortcut(
            lnk, sys.executable, tmp_path / "app.py", tmp_path, ico, "Rafiq", "Rafiq.Test.App"
        )
        assert result is False

    def test_changed_icon_rewrites_the_shortcut(self, icon_module, tmp_path):
        ico, lnk = self._write(icon_module, tmp_path, b"a" * 200)
        ico.write_bytes(b"b" * 4096)
        result = icon_module.write_windows_shortcut(
            lnk, sys.executable, tmp_path / "app.py", tmp_path, ico, "Rafiq", "Rafiq.Test.App"
        )
        assert result is True
        assert icon_module.read_windows_shortcut(lnk)["icon_stamp"] == icon_module._icon_stamp(ico)


class TestHeadFacePng:
    """The PNG Mission Control's header inlines has to track the .ico.

    It is a second file written from the same artwork, which is exactly the
    shape of bug that let the old icon drift: two artifacts, one of them
    refreshed and the other quietly left stale. Staleness is therefore keyed
    off the .ico's mtime rather than the PNG merely existing.
    """

    def _setup(self, icon_module, tmp_path, monkeypatch, ico_mtime, png_mtime=None):
        ico = tmp_path / "rafiq.ico"
        ico.write_bytes(b"ico")
        face = tmp_path / "rafiq-head.png"
        if png_mtime is not None:
            face.write_bytes(b"old")
        os.utime(ico, (ico_mtime, ico_mtime))
        if png_mtime is not None:
            os.utime(face, (png_mtime, png_mtime))
        monkeypatch.setattr(icon_module, "ICON_PATH", ico)
        monkeypatch.setattr(icon_module, "HEAD_FACE_PATH", face)
        return face

    def test_writes_a_square_png(self, icon_module, tmp_path, monkeypatch):
        face = self._setup(icon_module, tmp_path, monkeypatch, 1000)
        out = icon_module.ensure_head_face()
        data = out.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack_from(">II", data, 16) == (128, 128)

    def test_missing_png_is_written(self, icon_module, tmp_path, monkeypatch):
        face = self._setup(icon_module, tmp_path, monkeypatch, 1000)
        assert not face.exists()
        icon_module.ensure_head_face()
        assert face.exists()

    def test_older_png_is_refreshed_when_the_icon_changes(
        self, icon_module, tmp_path, monkeypatch
    ):
        face = self._setup(icon_module, tmp_path, monkeypatch, 2000, png_mtime=1000)
        icon_module.ensure_head_face()
        assert face.stat().st_mtime >= 2000

    def test_current_png_is_left_alone(self, icon_module, tmp_path, monkeypatch):
        face = self._setup(icon_module, tmp_path, monkeypatch, 1000, png_mtime=2000)
        icon_module.ensure_head_face()
        # Untouched: still the placeholder bytes, not a re-rendered PNG.
        assert face.read_bytes() == b"old"


class TestHeadArtwork:
    def test_missing_artwork_falls_back_to_the_2d_head(self, icon_module, tmp_path, monkeypatch):
        from ui import avatar_portrait

        art = avatar_portrait._render_avatar_pixmap(64).toImage()
        monkeypatch.setattr(avatar_portrait, "HEAD_ART_PATH", tmp_path / "missing.png")
        drawn = avatar_portrait._render_avatar_pixmap(64).toImage()
        assert (drawn.width(), drawn.height()) == (64, 64)
        assert drawn.pixelColor(32, 20).alpha() > 0
        assert drawn != art


@pytest.fixture(params=["artwork", "2d"])
def head_source(request, tmp_path, monkeypatch):
    if request.param == "2d":
        from ui import avatar_portrait

        monkeypatch.setattr(avatar_portrait, "HEAD_ART_PATH", tmp_path / "missing.png")


@pytest.mark.usefixtures("head_source")
class TestHeadOnlyCrop:
    """The icon shows the head alone.

    The avatar still paints its whole body into the scratch render, and the
    body is wider than the head's chin, so cropping has to be a real mask - not
    a reframe. An earlier attempt clipped instead, but the avatar's draw method
    sets its own clip paths around the head and screen, which silently replaced
    the outer one, and a band of shoulder showed under the skull at every size.
    """

    def test_body_pixels_are_absent_below_the_head(self, icon_module):
        from ui.avatar_portrait import _render_avatar_pixmap

        side = 256
        pixmap = _render_avatar_pixmap(side, head_only=True)
        image = pixmap.toImage()
        # The shoulders/legs occupy the bottom of a full-body render; nothing
        # head-shaped is ever down there.
        bottom_band = [
            image.pixelColor(x, y)
            for y in range(int(side * 0.92), side)
            for x in range(0, side, 4)
        ]
        assert all(c.alpha() == 0 for c in bottom_band), "body leaked into the icon"

    def test_head_reaches_the_frame_so_it_is_not_tiny(self, icon_module):
        from ui.avatar_portrait import _render_avatar_pixmap

        side = 256
        image = _render_avatar_pixmap(side, head_only=True).toImage()
        painted = [
            (x, y)
            for y in range(side)
            for x in range(side)
            if image.pixelColor(x, y).alpha() > 40
        ]
        width = max(x for x, _ in painted) - min(x for x, _ in painted)
        assert width > side * 0.7, "head does not fill the square"

    def test_full_body_mode_still_keeps_the_body(self, icon_module):
        from ui.avatar_portrait import _render_avatar_pixmap

        side = 256
        image = _render_avatar_pixmap(side, head_only=False).toImage()
        # The art stops at the 7% margin, so scan the bottom fifth rather than
        # the last few rows, where a full-body render is already past the feet.
        bottom_band = [
            image.pixelColor(x, y).alpha()
            for y in range(int(side * 0.80), side)
            for x in range(0, side, 4)
        ]
        assert any(a > 0 for a in bottom_band), "full-body mode lost the legs"


class TestPixmapSizes:
    def test_pixmap_is_exactly_the_size_requested(self, icon_module):
        """QIcon reports sizes by pixel count, so oversampling must not leak out."""
        pixmap = icon_module.make_rafiq_pixmap(32)
        assert (pixmap.width(), pixmap.height()) == (32, 32)

    def test_supersampled_pixmap_scales_back_down(self, icon_module):
        pixmap = icon_module._supersampled_pixmap(16)
        assert (pixmap.width(), pixmap.height()) == (16, 16)
