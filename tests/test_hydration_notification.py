"""Offscreen unit tests for the bottom-corner hydration notification and water sound."""

import io
import os
import struct
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from ui import hydration_notification as hn


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def make_toast(qapp):
    toasts = []

    def build(**kwargs):
        toast = hn.HydrationNotification(**kwargs)
        toasts.append(toast)
        return toast

    yield build

    for toast in toasts:
        toast.close()
        toast.deleteLater()
    QApplication.processEvents()


class TestWaterSound:
    def test_build_water_drop_wav_is_valid_non_silent_pcm(self):
        data = hn.build_water_drop_wav()
        assert data[:4] == b"RIFF"

        with wave.open(io.BytesIO(data), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 22050
            frames = wf.readframes(wf.getnframes())

        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        assert max(abs(s) for s in samples) > 1000
        # Keep volume gentle (well below clipping)
        assert max(abs(s) for s in samples) < 20000

    def test_get_water_drop_wav_caches_buffer_for_async_playback(self):
        first = hn.get_water_drop_wav()
        second = hn.get_water_drop_wav()
        assert first is second

    def test_play_water_sound_uses_async_memory_flags(self, monkeypatch):
        calls = []

        def fake_play(sound, flags):
            calls.append((sound, flags))

        monkeypatch.setattr(hn.winsound, "PlaySound", fake_play)
        assert hn.play_water_sound() is True
        assert len(calls) == 1
        sound, flags = calls[0]
        assert sound == hn.get_water_drop_wav()
        assert flags & hn.winsound.SND_MEMORY
        assert flags & hn.winsound.SND_ASYNC
        assert flags & hn.winsound.SND_NODEFAULT

    def test_play_water_sound_swallows_audio_errors(self, monkeypatch):
        def failing_play(sound, flags):
            raise RuntimeError("no audio device")

        monkeypatch.setattr(hn.winsound, "PlaySound", failing_play)
        assert hn.play_water_sound() is False


class TestPixelDropAndToast:
    def test_pixel_drop_renders_offscreen_across_frames(self, qapp):
        drop = hn.PixelDropWidget(pixel_size=4)
        for _ in range(4):
            pixmap = QPixmap(drop.size())
            pixmap.fill(Qt.transparent)
            drop.render(pixmap)
            assert not pixmap.isNull()
            drop._advance_frame()
        drop.deleteLater()
        QApplication.processEvents()

    def test_toast_positions_in_bottom_right_corner_and_plays_sound(self, make_toast, monkeypatch):
        played = []
        monkeypatch.setattr(hn, "play_water_sound", lambda: played.append(True) or True)

        toast = make_toast()
        flags = toast.windowFlags()
        assert flags & Qt.FramelessWindowHint
        assert flags & Qt.WindowStaysOnTopHint
        assert flags & Qt.WindowDoesNotAcceptFocus

        toast.show_reminder(
            water_count=2,
            daily_goal=4,
            message="Drink a glass of water.",
            play_sound=True,
            auto_dismiss_ms=0,
        )
        QApplication.processEvents()

        assert toast.isVisible()
        assert toast.message_label.text() == "Drink a glass of water."
        assert toast.progress_label.text() == "2 / 4 glasses today"
        assert played == [True]

        avail = QApplication.primaryScreen().availableGeometry()
        assert toast.x() == max(avail.left(), avail.right() - toast.width() - hn.EDGE_MARGIN_PX)
        assert toast.y() == max(avail.top(), avail.bottom() - toast.height() - hn.EDGE_MARGIN_PX)

    def test_log_water_button_invokes_callback_and_hides(self, make_toast, monkeypatch):
        monkeypatch.setattr(hn, "play_water_sound", lambda: True)
        logged = []
        emitted = []

        toast = make_toast(on_log_water=lambda: logged.append(1))
        toast.water_logged.connect(lambda: emitted.append(True))
        toast.show_reminder(water_count=1, play_sound=False, auto_dismiss_ms=0)
        assert toast.isVisible()

        toast.log_btn.click()
        QApplication.processEvents()

        assert logged == [1]
        assert emitted == [True]
        assert not toast.isVisible()

    def test_snooze_button_invokes_callback_and_hides(self, make_toast, monkeypatch):
        monkeypatch.setattr(hn, "play_water_sound", lambda: True)
        snoozed_cb = []
        snoozed_sig = []

        toast = make_toast(on_snooze=lambda mins: snoozed_cb.append(mins))
        toast.snoozed.connect(lambda mins: snoozed_sig.append(mins))
        toast.show_reminder(water_count=1, play_sound=False, auto_dismiss_ms=0)
        assert toast.isVisible()

        toast.snooze_btn.click()
        QApplication.processEvents()

        assert snoozed_cb == [15]
        assert snoozed_sig == [15]
        assert not toast.isVisible()


def test_focus_timer_snooze_delays_hydration_reminder(qapp):
    from companion.focus_timer import FocusTimerManager

    mgr = FocusTimerManager()
    try:
        mgr.water_reminder_due = True
        events = []
        mgr.hydration_updated.connect(lambda count, due: events.append((count, due)))

        mgr.snooze_water_reminder(15)

        assert mgr.water_reminder_due is False
        assert 14 <= mgr.minutes_until_water_reminder <= 15
        assert events == [(mgr.water_count, False)]
    finally:
        mgr._timer.stop()
        mgr.deleteLater()
        QApplication.processEvents()
