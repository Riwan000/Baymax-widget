"""Plays the pre-rendered 3D Rafiq (ui/assets/rafiq_sprites.zip) in the avatar window.

The frames are rendered in Blender by the rafiq-3d project, all from one fixed
camera, so every clip shares a foot point and a scale: swapping clips never makes
him jump, and the green and armoured robots line up exactly mid-transformation.
Pre-rendered frames instead of live 3D because the widget is always on screen and
must stay cheap: a frame is one drawPixmap.

Two parts, kept apart so the logic is testable without a window:
- SpritePack decodes frames on demand from the zip.
- SpriteDirector turns AvatarWindow's state machine into "which frame now".
"""

import io
import json
import logging
import zipfile
import zlib
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPixmap

logger = logging.getLogger(__name__)

PACK_PATH = Path(__file__).resolve().parent / "assets" / "rafiq_sprites.zip"
REQUIRED_CLIPS = ("Idle", "Walk", "Working", "Sleep", "Wave", "Turn",
                  "Transform", "Hover", "Alert", "HoverTurn", "Dock", "DockSleep")
# Decoded frames kept in memory. Longer than any clip, so loops decode once.
CACHE_FRAMES = 60
# Everything a missing, damaged or swapped pack can raise while being read.
PACK_ERRORS = (OSError, EOFError, KeyError, TypeError, ValueError, zipfile.BadZipFile, zlib.error)


class SpritePack:
    def __init__(self, path=PACK_PATH):
        # Held in memory (4 MB): a pack replaced on disk must not affect a running widget.
        self._zip = zipfile.ZipFile(io.BytesIO(Path(path).read_bytes()))
        manifest = json.loads(self._zip.read("manifest.json"))
        self.pixels_per_unit = float(manifest["pixels_per_unit"])
        self.clips = manifest["clips"]
        missing = [name for name in REQUIRED_CLIPS if name not in self.clips]
        if missing or self.pixels_per_unit <= 0:
            raise ValueError(f"sprite pack is incomplete: {missing}")
        self._cache = OrderedDict()

    def count(self, clip):
        return self.clips[clip]["count"]

    def pixmap(self, clip, index, scale, dpr):
        """One frame sized for `scale` logical px per character unit.

        Scaled once to real device pixels and cached: letting the painter shrink
        a 2x image on every paint is both slower and visibly rougher.
        """
        key = (clip, index, scale, dpr)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        image = QImage.fromData(self._zip.read(f"{clip}/{index:03d}.webp"))
        if image.isNull():
            raise ValueError(f"cannot decode sprite {clip}/{index}")
        ratio = scale * dpr / self.pixels_per_unit
        pixmap = QPixmap.fromImage(image.scaled(
            max(1, round(image.width() * ratio)), max(1, round(image.height() * ratio)),
            Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        pixmap.setDevicePixelRatio(dpr)
        self._cache[key] = pixmap
        if len(self._cache) > CACHE_FRAMES:
            self._cache.popitem(last=False)
        return pixmap

    def offset(self, clip, scale):
        """Top-left corner of the clip's frames relative to his feet, logical px."""
        x, y = self.clips[clip]["offset"]
        ratio = scale / self.pixels_per_unit
        return QPointF(x * ratio, y * ratio)


def load_pack(path=PACK_PATH):
    """The pack, or None (logged) so the avatar falls back to its 2D drawing."""
    try:
        return SpritePack(path)
    except PACK_ERRORS:
        logger.warning("3D Rafiq sprites unavailable; using the 2D drawing", exc_info=True)
        return None


# One tick is one 30 fps frame; the clips store every second one.
TICKS_PER_FRAME = 2
SUIT_UP_STEP = 0.75  # stored frames per tick: the 3.6 s clip plays in about 2.4 s
SUIT_OFF_STEP = 1.0
TURN_STEP = 0.5
ALERT_TICKS = 72  # one full wave at you...
FLY_TICKS = 144  # ...then three hover loops along the taskbar
TYPE_TICKS = 240  # 8 s typing at you...
STROLL_TICKS = 360  # ...then 12 s along the taskbar, about 250 px
DOCKED_SCALE = 0.74  # small enough to fit the recharge bay
DOCK_FADE = 0.2  # share of docking spent swapping the standing robot for the seated one
GROW_SHARE = 0.35  # of waking up: grows out of the box, then waves

SIDE_STATES = ("waddling", "walking_to_box")
DOCK_STATES = ("in_box_sleeping", "inflating_out", "deflating_in")


class SpriteDirector:
    """Chooses the frame for each tick, inserting turns and the suit-up between states.

    He only ever suits up, waves or types facing you, and only walks or flies
    side-on, so each change of mind first plays the turn that connects them.
    """

    def __init__(self, counts):
        self._counts = counts
        self._last_suit = counts["Transform"] - 1
        self._last_turn = counts["Turn"] - 1
        self.suit = 0.0  # stored Transform frame: 0 green, last armoured
        self._turn = float(self._last_turn)  # 0 side-on, last facing you
        self._facing = 1
        self._ticks = 0
        self._armed_ticks = 0
        self._work_ticks = 0
        self._started = False
        self.clip, self.index, self.scale = "Idle", 0, 1.0
        self.seated = 0.0  # 1 asleep in the pod, 0 out of it, between while swapping
        self._dock_scale = DOCKED_SCALE  # where waking up starts growing from

    @property
    def moving(self):
        """Whether his feet (or jets) are carrying him sideways right now."""
        return self.clip in ("Walk", "Hover")

    @property
    def mirrored(self):
        return self._facing < 0 and self._turn < self._last_turn

    @property
    def suit_share(self):
        return self.suit / self._last_suit

    @property
    def airborne(self):
        """0 on the ground, 1 at hover height; lift-off is the clip's last quarter."""
        return max(0.0, (self.suit_share - 0.75) / 0.25)

    @property
    def headroom(self):
        """0 to 1: how far the bubble must rise. Early, as helmet plates fly in overhead."""
        return min(1.0, max(0.0, (self.suit_share - 0.3) / 0.2))

    def ensure_started(self, state, progress):
        """Without a tick yet (a still, a screenshot), show the settled pose."""
        if self._started:
            return
        self.suit = float(self._last_suit) if state == "permission" else 0.0
        self._settle(state, 1, progress)

    def advance(self, state, direction, progress):
        self._started = True
        if state in DOCK_STATES:
            self.suit = 0.0
        else:
            self.seated = 0.0
        if state != "working":
            self._work_ticks = 0
        armed = state == "permission"
        if armed and self.suit < self._last_suit:
            if self._turn_to(self._last_turn):
                self.suit = min(self._last_suit, self.suit + SUIT_UP_STEP)
                self._show("Transform", int(self.suit))
            self._armed_ticks = 0
            return
        if not armed and self.suit > 0:
            if self._turn_to(self._last_turn):
                self.suit = max(0.0, self.suit - SUIT_OFF_STEP)
                self._show("Transform", int(self.suit))
            return
        self._settle(state, direction, progress)

    def _show(self, clip, index, scale=1.0):
        if clip != self.clip:
            self._ticks = 0
        self.clip, self.index, self.scale = clip, index, scale

    def _loop(self, clip):
        self._show(clip, 0)
        self.index = self._ticks // TICKS_PER_FRAME % self._counts[clip]
        self._ticks += 1

    def _turn_to(self, target):
        """Steps the turn towards target; True once he is there."""
        if self._turn == target:
            return True
        step = TURN_STEP if target > self._turn else -TURN_STEP
        self._turn = min(float(self._last_turn), max(0.0, self._turn + step))
        self._show("HoverTurn" if self.suit >= self._last_suit else "Turn", int(self._turn))
        return False

    def _go_side_on(self, direction):
        if self._facing != direction:
            if not self._turn_to(self._last_turn):
                return False
            self._facing = direction  # facing you, so the flip cannot be seen
        return self._turn_to(0)

    def _settle(self, state, direction, progress):
        if state in DOCK_STATES:
            self._settle_docked(state, progress)
        elif state == "permission":
            waving = self._armed_ticks % (ALERT_TICKS + FLY_TICKS) < ALERT_TICKS
            if self._turn_to(self._last_turn) if waving else self._go_side_on(direction):
                self._loop("Alert" if waving else "Hover")
                self._armed_ticks += 1
        elif state == "working":
            # Typing on the spot for as long as anything ran meant he never walked
            # at all for someone who always has a session running.
            typing = self._work_ticks % (TYPE_TICKS + STROLL_TICKS) < TYPE_TICKS
            if self._turn_to(self._last_turn) if typing else self._go_side_on(direction):
                self._loop("Working" if typing else "Walk")
                self._work_ticks += 1
        elif state in SIDE_STATES:
            if self._go_side_on(direction):
                self._loop("Walk")
        elif self._turn_to(self._last_turn):
            self._loop("Idle")

    def _settle_docked(self, state, progress):
        if state == "in_box_sleeping":
            self._turn = float(self._last_turn)
            # The timer runs at the nap clip's own 5 fps in here: one frame per tick.
            self.seated = 1.0
            self._dock_scale = DOCKED_SCALE
            self._show("DockSleep", 0)
            self.index = self._ticks % self._counts["DockSleep"]
            self._ticks += 1
        elif state == "deflating_in":
            if self._turn_to(self._last_turn):
                self._show("Sleep", 0)
            self.scale = self._dock_scale = 1.0 - (1.0 - DOCKED_SCALE) * progress
            self.seated = min(1.0, max(0.0, (progress - 1.0 + DOCK_FADE) / DOCK_FADE))
        else:
            self._turn = float(self._last_turn)
            # Never more seated than he was: he may be woken before he sat down.
            self.seated = min(self.seated, max(0.0, 1.0 - progress / DOCK_FADE))
            grown = min(1.0, progress / GROW_SHARE)
            waved = max(0.0, progress - GROW_SHARE) / (1.0 - GROW_SHARE)
            last = self._counts["Wave"] - 1
            self._show("Wave", min(last, int(waved * last)), self._dock_scale + (1.0 - self._dock_scale) * grown)
