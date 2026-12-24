"""Always-on-top desktop avatar companion (Rafiq) roaming along the taskbar.

Shows the pre-rendered 3D Rafiq (ui/avatar_sprites.py): walking, typing while
tools run, sleeping in his dock, and suiting up in maroon jet armour when a
session needs approval. Everything below that draws a robot by hand is the 2D
version, which takes over if the sprite pack is missing or damaged and is still
the source of the app icon (ui/avatar_portrait.py).

The 2D Rafiq: a malachite-green screen-faced bot.
- Normal mode: big rounded head with a dark glass screen and acid-lime eyes,
  small body and stubby legs, slow waddle along the taskbar. (The drawing
  method is still called _draw_white_inflatable_rafiq for historical reasons -
  the name is a lie, kept only so paintEvent, hover hit-testing and the tests
  did not all have to move with it.)
- Idle mode: returns to Malachite & Spruce recharge station box and deflates to sleep.
- Wake up: inflates up out of the recharge station when sessions start.
- Working mode: sweeping vertical malachite-green / white scan beam while tools run.
- Alert mode: suits up in Malachite & Spruce superhero mech armor with jet thrusters,
  flying and hovering along the taskbar (no walking or jumping).
- Clean matte speech bubble: tracks Rafiq in real time without glow.
- Clicking Rafiq toggles the full multi-task session window directly above his head.
"""

import logging
import math
from colorsys import hsv_to_rgb
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QWidget

from ui.avatar_sprites import PACK_ERRORS, SpriteDirector, load_pack

logger = logging.getLogger(__name__)

# Animation & physics constants
# A hue rotation speed rather than a fixed offset: a constant offset would
# look like five different rim colours frozen in place, while sweeping them
# keeps the neon reading as one light source.
RIM_SPIN = 0.0009

SLEEP_INTERVAL_MS = 1000
SPRITE_SLEEP_INTERVAL_MS = 200  # the 3D nap is a 5 fps clip; a paint costs well under 1 ms
TICK_INTERVAL_MS = 33  # 30 FPS: halved composite load; sub-pixel snap made 60 FPS stutter anyway
SLOW_WADDLE_SPEED = 0.7  # px/tick doubled to hold the same px/sec at the lower tick rate
FLIGHT_SPEED = 1.1  # px/tick doubled for the 30 FPS tick
RECHARGE_SPEED = 1.3  # px/tick doubled for the 30 FPS tick
WADDLE_FREQ = 0.03  # scaled down with the tick rate to keep the sway period the same
SCAN_CYCLE_SPEED = 0.033  # scaled with the tick rate to keep the scan period the same

# Window dimensions for the roaming avatar. The body grew when it stopped
# being a stack of pixel blocks (see _draw_white_inflatable_rafiq), so the
# window - and with it _ground_y, which is derived from the height - had to
# grow too or the bubble would overlap his head.
#
# The 3D Rafiq keeps the 2D size and window. He was tried at twice the size so
# his face pixels and joints read, but he took up too much of the desktop.
SPRITE_PACK = load_pack()
BASE_SCALE = 2.4  # logical px per character unit in the 2D design
BODY_SCALE = BASE_SCALE
AVATAR_WINDOW_WIDTH = 190
AVATAR_WINDOW_HEIGHT = 132
if SPRITE_PACK is not None:
    # Matched to his stride, so his boots don't skate along the taskbar.
    SLOW_WADDLE_SPEED = RECHARGE_SPEED = 0.65
GROUND_MARGIN = 8  # from the feet to the window's bottom edge
SPRITE_BUBBLE_Y = 14  # just clear of his head when he stands
SPRITE_BUBBLE_Y_FLYING = 4

# Color cache: the paint path builds dozens of QColor objects every frame, and
# QColor("literal") / QColor(r,g,b,a) re-parses and re-allocates on each call.
# The palette is static, so memoizing by key removes that per-frame garbage
# (and the GC pressure that came with it) without changing any rendered pixel.
_COLOR_CACHE = {}


def _c(key):
    col = _COLOR_CACHE.get(key)
    if col is None:
        if isinstance(key, tuple):
            col = QColor(*key)
        else:
            col = QColor(key)
        _COLOR_CACHE[key] = col
    return col


AVATAR_STATES = (
    "in_box_sleeping", "inflating_out", "waddling", "working", "permission",
    "walking_to_box", "deflating_in",
)


class AvatarWindow(QWidget):
    clicked = Signal()
    permission_clicked = Signal(list)  # emits all sessions currently in permission state


    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(AVATAR_WINDOW_WIDTH, AVATAR_WINDOW_HEIGHT)

        # State machine:
        # 'in_box_sleeping' | 'inflating_out' | 'waddling' | 'working' |
        # 'permission' (flying mech suit) | 'walking_to_box' | 'deflating_in'
        self._state = "in_box_sleeping"
        self._frame = 0
        self._transition_prog = 0.0

        # Movement tracking
        self._dir = 1
        self._screen_x = 100
        self._home_x = 60
        self._min_x = 40
        self._max_x = 600

        # Session data
        self._sessions = []
        self._current_task_text = ""
        self._current_task_sub = ""
        self._current_task_icon = ""
        self._bubble_visible = True
        self._paused = False

        # Ticker rotation for multi-task preview in the bubble
        self._ticker_index = 0
        self._skydive_active = False
        self._skydive_text = ""
        self._skydive_confirm = False
        self._ticker_timer = QTimer(self)
        self._ticker_timer.timeout.connect(self._rotate_ticker)
        self._ticker_timer.start(3000)

        # Drag and drop tracking
        self._is_dragging = False
        self._drag_start_pos = None
        self._drag_offset = None
        self._target_ground_y = 0
        self._last_moved_x = None
        self._last_moved_y = None
        self._last_render_sig = None

        self._sprites = SPRITE_PACK
        self._director = None
        if self._sprites is not None:
            self._director = SpriteDirector({name: clip["count"] for name, clip in self._sprites.clips.items()})

        # Main animation & physics loop
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start(TICK_INTERVAL_MS)

        app = QApplication.instance()
        if app:
            app.screenAdded.connect(self._on_screens_changed)
            app.screenRemoved.connect(self._on_screens_changed)

        self._reposition_to_taskbar()

    def _recalculate_screen_bounds(self):
        screens = QApplication.screens()
        if not screens:
            return
        self._min_x = min(s.availableGeometry().x() for s in screens) + 40
        self._max_x = max(s.availableGeometry().x() + s.availableGeometry().width() for s in screens) - AVATAR_WINDOW_WIDTH - 40

    def _on_screens_changed(self, _screen=None):
        self._recalculate_screen_bounds()
        self._reposition_to_taskbar()

    def _reposition_to_taskbar(self):
        self._recalculate_screen_bounds()
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self._home_x = avail.x() + 60
        self._ground_y = avail.y() + avail.height() - AVATAR_WINDOW_HEIGHT
        self._target_ground_y = self._ground_y

        if self._state == "in_box_sleeping":
            self._screen_x = self._home_x
        self._last_moved_x = int(round(self._screen_x))
        self._last_moved_y = int(round(self._ground_y))
        self.move(self._last_moved_x, self._last_moved_y)

    def set_sessions(self, sessions):
        self._sessions = sessions or []
        self._evaluate_state()
        self._sync_anim_timer()

    def export_position(self):
        return {
            "x": self._screen_x, "y": self._ground_y, "home_x": self._home_x,
            "dir": self._dir, "state": self._state, "progress": self._transition_prog,
        }

    def restore_position(self, position):
        """Carries on where the widget this one replaces left off, instead of
        climbing out of the box again after every update."""
        if position.get("state") not in AVATAR_STATES:
            return
        self._state = position["state"]
        self._transition_prog = float(position["progress"])
        self._dir = -1 if position["dir"] < 0 else 1
        self._home_x = float(position["home_x"])
        self._screen_x = min(max(float(position["x"]), self._min_x), self._max_x)
        self._ground_y = float(position["y"])
        self._last_moved_x = int(round(self._screen_x))
        self._last_moved_y = int(round(self._ground_y))
        self.move(self._last_moved_x, self._last_moved_y)

    def set_skydive_status(self, active, text="", awaiting_confirm=False):
        """Syncs active Skydive co-pilot state into Rafiq's animation & bubble."""
        self._skydive_active = bool(active)
        self._skydive_text = str(text or "").strip()
        self._skydive_confirm = bool(awaiting_confirm)
        self._evaluate_state()
        self._sync_anim_timer()
        self.update()

    def set_paused(self, paused):
        self._paused = paused
        self._sync_anim_timer()

    def _sync_anim_timer(self):
        # Stop the 30 FPS tick when paused or hidden, and throttle to 1 Hz
        # while asleep inside the recharge box so idle CPU stays near zero.
        if self._paused or not self.isVisible():
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            return
        # The 3D nap advances one frame per tick, so it always needs its own rate.
        settled = self._sprites is not None or (self._transition_prog >= 1.0 and not self._is_dragging)
        if self._state == "in_box_sleeping" and settled:
            interval = SLEEP_INTERVAL_MS if self._sprites is None else SPRITE_SLEEP_INTERVAL_MS
            if not self._anim_timer.isActive() or self._anim_timer.interval() != interval:
                self._anim_timer.start(interval)
        else:
            if not self._anim_timer.isActive() or self._anim_timer.interval() != TICK_INTERVAL_MS:
                self._anim_timer.start(TICK_INTERVAL_MS)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_anim_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_anim_timer()

    def is_paused(self):
        return self._paused

    def set_bubble_visible(self, visible):
        self._bubble_visible = bool(visible)
        self.update()

    def _evaluate_state(self):
        has_permission = any(s.display_status == "permission" for s in self._sessions) or self._skydive_confirm
        has_running = any(s.display_status == "running" for s in self._sessions) or self._skydive_active
        has_active = bool(self._sessions) or self._skydive_active

        if has_permission:
            if self._state in ("in_box_sleeping", "deflating_in"):
                self._state = "inflating_out"
                self._transition_prog = 0.0
            else:
                self._state = "permission"
        elif has_running:
            if self._state in ("in_box_sleeping", "deflating_in"):
                self._state = "inflating_out"
                self._transition_prog = 0.0
            elif self._state not in ("inflating_out", "deflating_in"):
                self._state = "working"
        elif has_active:
            if self._state in ("in_box_sleeping", "deflating_in"):
                self._state = "inflating_out"
                self._transition_prog = 0.0
            elif self._state not in ("inflating_out", "deflating_in"):
                self._state = "waddling"
        else:
            # Zero active sessions left - return to recharge station
            if self._state not in ("walking_to_box", "deflating_in", "in_box_sleeping"):
                self._state = "walking_to_box"

        self._update_bubble_text()

    def _rotate_ticker(self):
        if not self._sessions:
            return
        # Priority to permission sessions
        perm_sessions = [s for s in self._sessions if s.display_status == "permission"]
        if perm_sessions:
            s = perm_sessions[0]
            self._current_task_icon = ""
            self._current_task_text = f"{s.project} — Approval"
            detail = s.current_tool_detail or s.task or s.prompt or "Approval required"
            self._current_task_sub = detail[:32] + "…" if len(detail) > 32 else detail
            return

        self._ticker_index = (self._ticker_index + 1) % len(self._sessions)
        s = self._sessions[self._ticker_index]
        idx_str = f"[{self._ticker_index + 1}/{len(self._sessions)}]"

        if s.display_status == "running":
            self._current_task_icon = ""
            self._current_task_text = f"{s.project} {idx_str}"
            detail = s.current_tool_detail or "Processing..."
            self._current_task_sub = detail[:32] + "…" if len(detail) > 32 else detail
        elif s.display_status == "finished":
            self._current_task_icon = ""
            self._current_task_text = f"{s.project} {idx_str}"
            self._current_task_sub = "Completed"
        else:
            self._current_task_icon = ""
            self._current_task_text = f"{s.project} {idx_str}"
            self._current_task_sub = "Idle"

    def _update_bubble_text(self):
        if self._skydive_active:
            self._current_task_icon = ""
            self._current_task_text = "Confirmation Required" if self._skydive_confirm else "Screen Assistant"
            sub = self._skydive_text or "Assistant active"
            self._current_task_sub = sub[:32] + "…" if len(sub) > 32 else sub
            return
        if self._state == "in_box_sleeping":
            self._current_task_icon = ""
            self._current_task_text = "Standby"
            self._current_task_sub = "No active sessions"
        elif self._state == "walking_to_box":
            self._current_task_icon = ""
            self._current_task_text = "Returning to dock"
            self._current_task_sub = "All sessions idle"
        elif self._state == "inflating_out":
            self._current_task_icon = ""
            self._current_task_text = "Initializing"
            self._current_task_sub = "Session detected"
        elif self._sessions:
            self._rotate_ticker()

    def _can_travel(self):
        if self._sprites is None or self._state in ("deflating_in", "inflating_out"):
            return True
        return self._director.moving

    def _dock_visible(self):
        return self._state in ("in_box_sleeping", "deflating_in", "inflating_out") or (
            self._state == "walking_to_box" and abs(self._screen_x - self._home_x) < 40
        )

    def _sprite_render_sig(self):
        # Position is left out on purpose: moving the window does not change its
        # pixels, so he repaints at the clips' 15 fps rather than on every step.
        d = self._director
        return (
            self._state, d.clip, d.index, d.mirrored, round(d.scale, 3), d.suit,
            self._bubble_visible, self._current_task_text, self._current_task_sub,
            self._dock_visible(), round(d.seated, 3),
        )

    def _tick(self):
        self._frame += 1

        if self._sprites is not None and not self._paused:
            held = self._is_dragging and self._state in ("waddling", "working", "walking_to_box")
            self._director.advance("held" if held else self._state, self._dir, self._transition_prog)

        if not self._paused and not self._is_dragging:
            if not self._can_travel():
                pass  # turning, suiting up, waving or typing: he stands still for those
            elif self._state == "permission":
                # Smooth flight glide
                self._screen_x += self._dir * FLIGHT_SPEED
                if self._screen_x > self._max_x:
                    self._dir = -1
                elif self._screen_x < self._min_x:
                    self._dir = 1
            elif self._state == "waddling":
                # Gentle slow waddle
                self._screen_x += self._dir * SLOW_WADDLE_SPEED
                if self._screen_x > self._max_x:
                    self._dir = -1
                elif self._screen_x < self._min_x:
                    self._dir = 1
            elif self._state == "working":
                # The 3D stroll needs full walking speed or his boots skate; the
                # 2D one never stops, so it paces at half.
                pace = 0.5 if self._sprites is None else 1.0
                self._screen_x += self._dir * SLOW_WADDLE_SPEED * pace
                if self._screen_x > self._max_x:
                    self._dir = -1
                elif self._screen_x < self._min_x:
                    self._dir = 1
            elif self._state == "walking_to_box":
                if self._screen_x > self._home_x:
                    self._dir = -1
                    self._screen_x -= RECHARGE_SPEED
                    if self._screen_x <= self._home_x:
                        self._screen_x = self._home_x
                        self._state = "deflating_in"
                        self._transition_prog = 0.0
                else:
                    self._dir = 1
                    self._screen_x += RECHARGE_SPEED
                    if self._screen_x >= self._home_x:
                        self._screen_x = self._home_x
                        self._state = "deflating_in"
                        self._transition_prog = 0.0
            elif self._state == "deflating_in":
                self._transition_prog += 0.012
                if self._transition_prog >= 1.0:
                    self._transition_prog = 1.0
                    self._state = "in_box_sleeping"
                    self._update_bubble_text()
                    self._sync_anim_timer()
            elif self._state == "inflating_out":
                self._transition_prog += 0.015
                if self._transition_prog >= 1.0:
                    self._transition_prog = 1.0
                    self._state = "waddling"
                    self._dir = 1
                    self._update_bubble_text()

            # Dynamic ground adjustment: query screen every 45 frames (~0.75s) to eliminate DWM IPC overhead
            if self._frame % 90 == 0:  # ~0.75s at the 30 FPS tick
                center_x = int(self._screen_x + (AVATAR_WINDOW_WIDTH // 2))
                center_y = int(self._ground_y + (AVATAR_WINDOW_HEIGHT // 2))
                cur_screen = QApplication.screenAt(QPoint(center_x, center_y)) or QApplication.primaryScreen()
                if cur_screen:
                    avail = cur_screen.availableGeometry()
                    self._target_ground_y = avail.y() + avail.height() - AVATAR_WINDOW_HEIGHT

            if abs(self._ground_y - self._target_ground_y) > 0.5:
                self._ground_y += (self._target_ground_y - self._ground_y) * 0.1
            else:
                self._ground_y = self._target_ground_y

            # Only call OS move when integer pixel position actually changes
            ix = int(round(self._screen_x))
            iy = int(round(self._ground_y))
            if (ix, iy) != (self._last_moved_x, self._last_moved_y):
                self._last_moved_x = ix
                self._last_moved_y = iy
                self.move(ix, iy)

        # Repaint only when the rendered image can actually differ. The old code
        # called update() every tick, so a sleeping or idle Rafiq repainted the
        # whole translucent window 60x/second for no visible change. The paint
        # output is a pure function of state, integer position and animation
        # phase, so hashing those is enough to know when a frame is identical.
        render_sig = (
            self._state,
            int(round(self._screen_x)),
            int(round(self._ground_y)),
            self._dir,
            self._bubble_visible,
            self._current_task_text,
            self._current_task_sub,
            round(self._transition_prog, 3),
            round(self._ground_y - self._target_ground_y, 1),
            self._frame % 110 if self._state in ("in_box_sleeping", "inflating_out", "deflating_in") else 0,
            self._frame % 3 if self._state == "working" else 0,
        )
        if self._sprites is not None:
            render_sig = self._sprite_render_sig()
        if render_sig != self._last_render_sig:
            self._last_render_sig = render_sig
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_start_pos = event.globalPosition().toPoint()
            self._drag_offset = event.position().toPoint()
            self._is_dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (event.buttons() & Qt.LeftButton) and self._drag_start_pos is not None:
            dist = (event.globalPosition().toPoint() - self._drag_start_pos).manhattanLength()
            if not self._is_dragging and dist > 6:
                self._is_dragging = True

            if self._is_dragging:
                new_pos = event.globalPosition().toPoint() - self._drag_offset
                self.move(new_pos)
                self._screen_x = self.x()
                self._ground_y = self.y()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._is_dragging:
                self._is_dragging = False
                drop_pos = event.globalPosition().toPoint()
                target_screen = QApplication.screenAt(drop_pos) or QApplication.primaryScreen()
                if target_screen:
                    avail = target_screen.availableGeometry()
                    self._ground_y = avail.y() + avail.height() - AVATAR_WINDOW_HEIGHT
                    self._target_ground_y = self._ground_y
                    clamped_x = max(avail.x() + 10, min(self.x(), avail.x() + avail.width() - AVATAR_WINDOW_WIDTH - 10))
                    self._screen_x = clamped_x
                    self._last_moved_x = int(round(self._screen_x))
                    self._last_moved_y = int(round(self._ground_y))
                    self.move(self._last_moved_x, self._last_moved_y)

                    if self._state in ("in_box_sleeping", "deflating_in"):
                        self._home_x = self._screen_x
                self._drag_start_pos = None
                self._drag_offset = None
            else:
                self._drag_start_pos = None
                self._drag_offset = None
                # If any session needs permission, open the permission popup
                # for ALL pending permission sessions at once.
                perm_sessions = [
                    s for s in self._sessions if s.display_status == "permission"
                ]
                if perm_sessions:
                    self.permission_clicked.emit(perm_sessions)
                else:
                    self.clicked.emit()

        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)

        # Center Rafiq horizontally in window
        char_center_x = self.width() // 2
        ground_line_y = self.height() - GROUND_MARGIN
        scale = BODY_SCALE
        if self._sprites is not None:
            self._director.ensure_started(self._state, self._transition_prog)

        # 1. Draw Clean Matte Speech Bubble (Directly above him, zero glow)
        if self._bubble_visible and self._current_task_text:
            self._draw_speech_bubble(painter, char_center_x, ground_line_y)

        # 2. Draw Recharge Box (Drawn when sleeping, deflating, or inflating)
        if self._sprites is not None and self._dock_visible():
            self._draw_sprite_dock(painter, char_center_x, ground_line_y, scale)
        elif self._dock_visible():
            self._draw_recharge_box(painter, char_center_x, ground_line_y, scale)

        # 3. Draw Rafiq (Normal Inflatable or Armored Mech Suit)
        if self._sprites is not None:
            if self._state != "in_box_sleeping":  # asleep, the dock draws him
                painter.save()
                painter.translate(char_center_x, ground_line_y)
                painter.setOpacity(1.0 - self._director.seated)
                self._draw_sprite_shadow(painter, scale)
                self._draw_sprite(painter, scale)
                painter.restore()
        elif self._state != "in_box_sleeping" or self._transition_prog < 1.0:
            painter.save()
            painter.translate(char_center_x, ground_line_y)
            if self._dir == -1 and self._state != "in_box_sleeping":
                painter.scale(-1, 1)

            if self._state == "permission":
                self._draw_armored_flight_rafiq(painter, scale)
            else:
                self._draw_white_inflatable_rafiq(painter, scale)

            painter.restore()

        painter.end()

    # --- 3D RAFIQ (PRE-RENDERED FRAMES) ---
    def _draw_sprite(self, p, scale):
        """Current frame with his feet at the painter's origin."""
        d = self._director
        p.save()
        p.scale(-d.scale if d.mirrored else d.scale, d.scale)
        self._draw_frame(p, d.clip, d.index, scale)
        p.restore()

    def _draw_frame(self, p, clip, index, scale):
        if self._sprites is None:
            return
        try:
            pixmap = self._sprites.pixmap(clip, index, scale, self.devicePixelRatioF())
        except PACK_ERRORS:
            logger.exception("Reading a Rafiq sprite failed; switching to the 2D drawing")
            self._sprites = None
            self._sync_anim_timer()  # the 2D nap ticks slower
            self.update()
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(self._sprites.offset(clip, scale), pixmap)

    def _draw_sprite_dock(self, p, cx, ground_y, scale):
        """The charging pod: empty, or with him napping in it, or fading between."""
        d = self._director
        p.save()
        p.translate(cx, ground_y)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        for w, h, alpha in ((36.0, 3.6, 20), (31.0, 2.4, 38)):
            p.setBrush(_c((2, 16, 11, alpha)))
            p.drawEllipse(QRectF(-w / 2.0 * scale, (0.6 - h / 2.0) * scale, w * scale, h * scale))
        if d.seated < 1.0:
            self._draw_frame(p, "Dock", 0, scale)
        if d.seated > 0.0:
            p.setOpacity(d.seated)
            self._draw_frame(p, "DockSleep", d.index if d.clip == "DockSleep" else 0, scale)
        p.restore()

    def _draw_sprite_shadow(self, p, scale):
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setOpacity(p.opacity() * (1.0 - 0.6 * self._director.airborne))
        size = scale * self._director.scale * (1.0 - 0.25 * self._director.airborne)
        p.scale(size, size)
        self._draw_ground_shadow(p)
        p.restore()

    def _bubble_y(self):
        if self._sprites is None:
            return 6 if self._state == "permission" else 14
        lift = self._director.headroom
        return round(SPRITE_BUBBLE_Y + (SPRITE_BUBBLE_Y_FLYING - SPRITE_BUBBLE_Y) * lift)

    # --- SPEECH BUBBLE (CLEAN MATTE CARD, TRACKS HIM, ZERO GLOW) ---
    def _draw_speech_bubble(self, p, cx, ground_y):
        bubble_w = 176
        bubble_h = 28
        bubble_x = cx - (bubble_w // 2)
        bubble_y = self._bubble_y()

        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)

        # One closed outline traced by hand, tail included, rather than a
        # rounded rect plus a separate triangle. Unioning the two shapes left
        # the card's straight bottom edge drawn across the tail's mouth and the
        # tail itself as a detached nub below it - it never read as one shape.
        # Building the perimeter instead means the border bends into the tail
        # and back out, so there is no seam to hide.
        r = 6.0
        tail_half = 7.0
        tail_depth = 7.0
        top = bubble_y
        bottom = bubble_y + bubble_h
        left = bubble_x
        right = bubble_x + bubble_w

        bubble = QPainterPath()
        bubble.moveTo(left + r, top)
        bubble.lineTo(right - r, top)
        bubble.arcTo(right - 2 * r, top, 2 * r, 2 * r, 90, -90)
        bubble.lineTo(right, bottom - r)
        bubble.arcTo(right - 2 * r, bottom - 2 * r, 2 * r, 2 * r, 0, -90)
        bubble.lineTo(cx + tail_half, bottom)
        bubble.lineTo(cx, bottom + tail_depth)
        bubble.lineTo(cx - tail_half, bottom)
        bubble.lineTo(left + r, bottom)
        bubble.arcTo(left, bottom - 2 * r, 2 * r, 2 * r, 270, -90)
        bubble.lineTo(left, top + r)
        bubble.arcTo(left, top, 2 * r, 2 * r, 180, -90)
        bubble.closeSubpath()

        # Clean matte spruce card background (#061a14)
        p.setBrush(_c((6, 26, 20, 246)))
        p.setPen(_c((0, 168, 107, 90)))
        p.drawPath(bubble)

        # Text rendering
        p.setPen(Qt.NoPen)
        font_title = QFont("Segoe UI", 8)
        font_title.setBold(True)
        p.setFont(font_title)

        # Title
        p.setPen(_c("#f0fdf4"))
        title_line = (self._current_task_text or "").strip() if self._state == "permission" else f"{self._current_task_icon}  {self._current_task_text}".strip()
        p.drawText(bubble_x + 10, bubble_y + 12, title_line)

        # Subtitle
        font_sub = QFont("Segoe UI", 7)
        p.setFont(font_sub)
        p.setPen(_c("#7fbaa1"))
        p.drawText(bubble_x + 10, bubble_y + 23, self._current_task_sub)

        p.restore()

    # --- RECHARGE STATION (MALACHITE, SPRUCE & ROUNDED BAY) ---
    def _draw_recharge_box(self, p, cx, ground_y, s):
        is_charging = self._state in ("in_box_sleeping", "deflating_in")
        pulse = 0.5 + 0.5 * math.sin(self._frame * 0.054)

        p.save()
        p.translate(cx, ground_y)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)

        # Contact shadow beneath the dock
        for w, h, alpha in ((34.0, 3.6, 20), (28.0, 2.4, 38)):
            p.setBrush(_c((2, 16, 11, alpha)))
            p.drawEllipse(QRectF((-w / 2.0) * s, (0.85 - h / 2.0) * s, w * s, h * s))

        # Outer rounded spruce shell (sized so the rounded-box Rafiq + ear pods fit snugly)
        outer_rect = QRectF(-14.5 * s, -22.5 * s, 29.0 * s, 22.0 * s)
        outer = QPainterPath()
        outer.addRoundedRect(outer_rect, 4.0 * s, 4.0 * s)
        shell_grad = QLinearGradient(QPointF(0.0, outer_rect.top()), QPointF(0.0, outer_rect.bottom()))
        shell_grad.setColorAt(0.0, _c("#0e3d2f"))
        shell_grad.setColorAt(0.45, _c("#072219"))
        shell_grad.setColorAt(1.0, _c("#04140f"))
        p.setBrush(QBrush(shell_grad))
        p.setPen(QPen(_c("#00a86b"), 1.0 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(outer)
        p.setPen(Qt.NoPen)

        # Subtle top edge highlight on the outer shell
        hi_grad = QLinearGradient(QPointF(-10.0 * s, -21.8 * s), QPointF(10.0 * s, -21.8 * s))
        hi_grad.setColorAt(0.0, _c((120, 235, 190, 0)))
        hi_grad.setColorAt(0.35, _c((160, 250, 210, 95)))
        hi_grad.setColorAt(0.65, _c((160, 250, 210, 45)))
        hi_grad.setColorAt(1.0, _c((120, 235, 190, 0)))
        p.setPen(QPen(QBrush(hi_grad), 0.45 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(-10.0 * s, -21.75 * s), QPointF(10.0 * s, -21.75 * s))
        p.setPen(Qt.NoPen)

        # Recessed inner bay
        bay_rect = QRectF(-12.5 * s, -20.5 * s, 25.0 * s, 18.8 * s)
        bay = QPainterPath()
        bay.addRoundedRect(bay_rect, 3.0 * s, 3.0 * s)
        bay_grad = QLinearGradient(QPointF(0.0, bay_rect.top()), QPointF(0.0, bay_rect.bottom()))
        bay_grad.setColorAt(0.0, _c("#020d09"))
        bay_grad.setColorAt(0.55, _c("#061e16"))
        bay_grad.setColorAt(1.0, _c("#0b3024"))
        p.setBrush(QBrush(bay_grad))
        p.drawPath(bay)

        # Soft charging ambient glow inside the bay while docked
        if is_charging:
            glow = QRadialGradient(QPointF(0.0, -3.5 * s), 13.0 * s)
            glow.setColorAt(0.0, _c((184, 255, 0, int(18 + 22 * pulse))))
            glow.setColorAt(0.55, _c((0, 168, 107, int(16 + 14 * pulse))))
            glow.setColorAt(1.0, _c((0, 168, 107, 0)))
            p.save()
            p.setClipPath(bay)
            p.setBrush(QBrush(glow))
            p.drawRect(bay_rect)
            p.restore()

        # Current malachite screen-bot Rafiq sleeping inside the bay
        if self._state == "in_box_sleeping":
            p.save()
            p.setClipPath(bay)
            p.translate(0.0, 2.7 * s)
            orig_shadow = self._draw_ground_shadow
            self._draw_ground_shadow = lambda _painter: None
            try:
                self._draw_white_inflatable_rafiq(p, s * 0.88)
            finally:
                self._draw_ground_shadow = orig_shadow
            p.restore()

            # Front dock lip / charging rail so Rafiq feels tucked inside
            lip_rect = QRectF(-12.7 * s, -4.0 * s, 25.4 * s, 2.6 * s)
            lip = QPainterPath()
            lip.addRoundedRect(lip_rect, 1.0 * s, 1.0 * s)
            lip_grad = QLinearGradient(QPointF(0.0, lip_rect.top()), QPointF(0.0, lip_rect.bottom()))
            lip_grad.setColorAt(0.0, _c("#0f4735"))
            lip_grad.setColorAt(1.0, _c("#041610"))
            p.setBrush(QBrush(lip_grad))
            p.setPen(QPen(_c((0, 168, 107, 130)), 0.35 * s))
            p.drawPath(lip)
            p.setPen(Qt.NoPen)

            # Floating z's in soft acid-lime/mint matching the bot's eyes
            z_prog = (self._frame % 110) / 110.0
            for idx, (offset_x, delay, size_pt) in enumerate(((6.2, 0.0, 8), (9.4, 0.48, 6))):
                tp = (z_prog + delay) % 1.0
                alpha = int(235 * math.sin(tp * math.pi))
                p.setFont(QFont("Consolas", round(size_pt * s / BASE_SCALE), QFont.Bold))
                p.setPen(_c((210, 255, 160, alpha)))
                zx = (offset_x + math.sin(tp * math.pi * 2.0) * 0.9) * s
                zy = (-20.8 - tp * 7.5) * s
                p.drawText(QPointF(zx, zy), "z")
            p.setPen(Qt.NoPen)

        # Top charging indicator pill
        ind_rect = QRectF(-3.8 * s, -22.05 * s, 7.6 * s, 1.1 * s)
        ind_alpha = int(170 + 85 * pulse) if is_charging else 120
        ind_color = (184, 255, 0, ind_alpha) if is_charging else (0, 168, 107, ind_alpha)
        p.setBrush(_c(ind_color))
        p.drawRoundedRect(ind_rect, 0.55 * s, 0.55 * s)

        # Side charge-level bars on the left bezel
        for i in range(3):
            lit = is_charging and (((self._frame // 15) % 3) >= i)
            bar_color = "#b8ff00" if lit else "#144636"
            p.setBrush(_c(bar_color))
            p.drawRoundedRect(
                QRectF(-13.95 * s, (-9.0 - i * 3.0) * s, 1.0 * s, 2.0 * s),
                0.4 * s,
                0.4 * s,
            )

        # Base plinth
        plinth_rect = QRectF(-15.5 * s, -1.8 * s, 31.0 * s, 2.0 * s)
        p.setBrush(_c("#03100c"))
        p.drawRoundedRect(plinth_rect, 1.0 * s, 1.0 * s)
        p.restore()

    # --- 2.5D GROUND SHADOW ---
    def _draw_ground_shadow(self, p):
        # Stacked ellipses instead of a blur: QPainter's raster path has no
        # blur and a real one would need an offscreen surface every frame.
        # Drawn in character units and outside the waddle rotation, so
        # leaning never tilts the floor shadow.
        p.setPen(Qt.NoPen)
        cy = 0.85
        for width, height, alpha in ((20.0, 3.6, 18), (15.0, 2.6, 34), (10.0, 1.8, 54)):
            p.setBrush(_c((2, 16, 11, alpha)))
            p.drawEllipse(QRectF(-width / 2.0, cy - height / 2.0, width, height))
        p.setBrush(Qt.NoBrush)

    # --- MALACHITE SCREEN-BOT (BOX HEAD, ACID-LIME EYES) ---
    def _draw_white_inflatable_rafiq(self, p, s):
        # Still the one "normal body" entry point: paintEvent, the hover hit
        # test and the tests all call this name, so the drawing was swapped
        # inside it rather than renamed at every call site.
        is_sleeping = self._state == "in_box_sleeping"
        is_waddling = (self._state in ("waddling", "walking_to_box", "working"))
        waddle_freq = 0.03 if self._state == "working" else 0.045
        phase = math.sin(self._frame * waddle_freq)
        waddle = phase * 0.05 if is_waddling else 0.0
        bounce = abs(phase) * -1.0 if is_waddling else 0.0
        if is_sleeping:
            breathe = math.sin(self._frame * 0.027) * 0.3
            head_lag = math.sin(self._frame * 0.027 - 0.5) * 0.25
            head_tilt = 2.8 + math.sin(self._frame * 0.027) * 0.8
        else:
            breathe = math.sin(self._frame * 0.05) * 0.35  # slow idle body rise
            # Head lags behind the body (overlapping action) and glances down while
            # walking; locking it rigid is what makes a bob read as one sliding
            # cut-out.
            head_lag = math.sin(self._frame * 0.05 - 0.7) * 0.22
            head_tilt = phase * 3.0 if is_waddling else 0.0
        y = bounce + breathe

        inflate_scale_y = 1.0
        inflate_scale_x = 1.0
        if self._state == "deflating_in":
            inflate_scale_y = 1.0 - (self._transition_prog * 0.45)
            inflate_scale_x = 1.0 - (self._transition_prog * 0.15)
            y += self._transition_prog * 6.0
        elif self._state == "inflating_out":
            inflate_scale_y = 0.55 + (self._transition_prog * 0.45)
            inflate_scale_x = 0.85 + (self._transition_prog * 0.15)
            y += (1.0 - self._transition_prog) * 6.0

        # Character units: about 27 tall, feet at y ~ +0.85. One scale() call
        # instead of multiplying every literal also scales the contour pen,
        # keeping it hairline-thin at the app's 2.4 scale.
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(s, s)
        p.scale(inflate_scale_x, inflate_scale_y)
        p.setPen(Qt.NoPen)
        self._draw_ground_shadow(p)
        p.rotate(waddle * 57.2958)

        MALACHITE = "#00a86b"
        ACID = "#b8ff00"
        face_shade = (3, 26, 18)
        screen_shade = (16, 22, 6)

        # Everything is a rounded box, so the player is a rounded box too: no
        # straight corners anywhere, and the seams are grooves (a dark stroke
        # inside the light plate) rather than outline edges.
        seam_pen = QPen(_c((4, 32, 23, 105)), 0.28, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

        def _box(rect, radius, grad, pen=None, gradient_radius_frac=0.62):
            # radial gradient helper: bright toward the upper-left front face,
            # falling off to the shaded back and underside in one call.
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            if pen is not None:
                p.setPen(pen)
            if grad is not None:
                p.setBrush(QBrush(grad(rect, gradient_radius_frac)))
            p.drawPath(path)
            p.setPen(Qt.NoPen)
            return path

        def _radial_grad(c0, c1, focus_rel=(-0.42, -0.46)):
            def build(rect, radius_frac):
                fx = rect.x() + rect.width() * (0.5 + focus_rel[0])
                fy = rect.y() + rect.height() * (0.5 + focus_rel[1])
                g = QRadialGradient(QPointF(fx, fy), max(rect.width(), rect.height()) * radius_frac)
                g.setColorAt(0.0, _c(c0))
                g.setColorAt(0.55, _c(c1))
                g.setColorAt(1.0, _c("#00563a"))
                return g
            return build

        malachite_face = _radial_grad("#3fd598", "#00a86b")
        malachite_dark = _radial_grad("#12b578", "#00794b")

        # --- Legs: short rounded slabs, slightly splayed ---
        lift_l = max(0.0, phase) * 1.4 if is_waddling else 0.0
        lift_r = max(0.0, -phase) * 1.4 if is_waddling else 0.0
        leg_paths = []
        for side, lift in ((-1, lift_l), (1, lift_r)):
            leg_rect = QRectF(side * 2.6 - 2.0, -5.4 + y - lift, 4.0, 5.6)
            leg = _box(leg_rect, 1.5, malachite_dark, seam_pen, 0.5)
            leg_paths.append((leg, side))
            p.save()
            p.setClipPath(leg)
            # the body overhangs them; keep a soft dark contact instead of a
            # straight edge, which read as a shelf.
            contact = QLinearGradient(QPointF(0.0, -5.4 + y), QPointF(0.0, -3.6 + y))
            contact.setColorAt(0.0, _c((2, 20, 14, 130)))
            contact.setColorAt(1.0, _c((2, 20, 14, 0)))
            p.setBrush(QBrush(contact))
            p.drawRect(leg_rect.adjusted(-1.0, 0.0, 1.0, 0.0))
            p.restore()
            p.setPen(Qt.NoPen)

        # --- Body: small rounded slab the head sits on ---
        body_rect = QRectF(-4.4, -12.6 + y, 8.8, 11.0)
        body = _box(body_rect, 4.0, malachite_face, seam_pen, 0.62)
        p.save()
        p.setClipPath(body)
        body_spec = QRadialGradient(QPointF(-2.8, -10.6 + y), 4.2)
        body_spec.setColorAt(0.0, _c((255, 255, 255, 105)))
        body_spec.setColorAt(1.0, _c((255, 255, 255, 0)))
        p.setBrush(QBrush(body_spec))
        p.drawEllipse(QRectF(-6.4, -14.4 + y, 8.4, 8.4))
        body_core = QLinearGradient(QPointF(1.0, 0.0), QPointF(4.4, 0.0))
        body_core.setColorAt(0.0, _c(face_shade + (0,)))
        body_core.setColorAt(1.0, _c(face_shade + (70,)))
        p.setBrush(QBrush(body_core))
        p.drawRect(QRectF(0.8, -13.0 + y, 3.8, 11.6))
        # chest plate groove: the only detail on the body, so keep it centred.
        p.setPen(QPen(_c((4, 32, 23, 70)), 0.24))
        p.drawLine(QPointF(-2.0, -8.6 + y), QPointF(2.0, -8.6 + y))
        p.restore()
        p.setPen(Qt.NoPen)

        # --- Arm nubs: two small pegs that swing with the walk ---
        swing = phase * 2.4 if is_waddling else 0.0
        for side in (-1, 1):
            ax = side * 5.4
            arm_rect = QRectF(ax - 1.35, -11.8 + y - swing * side * 0.35, 2.7, 3.6)
            _box(arm_rect, 1.1, malachite_dark, seam_pen, 0.5)

        # --- Head: the big rounded box with the glass screen ---
        hy = y + head_lag
        p.save()
        p.translate(0.0, hy)
        p.rotate(head_tilt)
        head_rect = QRectF(-9.6, -25.4, 19.2, 13.4)
        head = _box(head_rect, 3.8, malachite_face, seam_pen, 0.72)

        p.save()
        p.setClipPath(head)
        # top light band + shaded right wall + dark under-lip: the three read
        # as a moulded shell rather than one flat colour.
        top_band = QLinearGradient(QPointF(0.0, -25.4), QPointF(0.0, -17.2))
        top_band.setColorAt(0.0, _c((255, 255, 255, 120)))
        top_band.setColorAt(0.45, _c((255, 255, 255, 30)))
        top_band.setColorAt(1.0, _c((255, 255, 255, 0)))
        p.setBrush(QBrush(top_band))
        p.drawRect(QRectF(-10.0, -25.6, 20.0, 8.4))
        right_wall = QLinearGradient(QPointF(3.0, 0.0), QPointF(9.6, 0.0))
        right_wall.setColorAt(0.0, _c(face_shade + (0,)))
        right_wall.setColorAt(1.0, _c(face_shade + (82,)))
        p.setBrush(QBrush(right_wall))
        p.drawRect(QRectF(2.6, -25.6, 7.2, 13.8))
        under_lip = QLinearGradient(QPointF(0.0, -15.0), QPointF(0.0, -12.0))
        under_lip.setColorAt(0.0, _c((2, 20, 14, 0)))
        under_lip.setColorAt(1.0, _c((2, 20, 14, 120)))
        p.setBrush(QBrush(under_lip))
        p.drawRect(QRectF(-10.0, -15.2, 20.0, 3.4))
        # top-left corner glint: a short bright arc, not a full highlight ring
        p.setBrush(Qt.NoBrush)
        glint = QLinearGradient(QPointF(-8.0, -24.6), QPointF(2.0, -22.0))
        glint.setColorAt(0.0, _c((255, 255, 255, 165)))
        glint.setColorAt(1.0, _c((255, 255, 255, 0)))
        p.setPen(QPen(QBrush(glint), 0.7, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(-7.4, -23.9), QPointF(1.6, -23.9))
        p.restore()
        p.setPen(Qt.NoPen)

        # --- Screen: recessed dark glass, bezel groove, acid-lime eyes ---
        screen_rect = QRectF(-7.5, -23.6, 15.0, 10.0)
        screen = _box(screen_rect, 2.6, None, seam_pen)
        p.setBrush(_c((2, 18, 12)))
        p.drawPath(screen)

        p.save()
        p.setClipPath(screen)
        # The screen sits in a shadowed well: a thin dark ring around the glass
        # is what makes it read as inset instead of a sticker on the front.
        well = QLinearGradient(QPointF(0.0, -23.6), QPointF(0.0, -13.6))
        well.setColorAt(0.0, _c((0, 10, 7, 230)))
        well.setColorAt(0.4, _c((0, 14, 9, 90)))
        well.setColorAt(0.75, _c((0, 14, 9, 40)))
        well.setColorAt(1.0, _c((0, 10, 7, 190)))
        p.setBrush(QBrush(well))
        p.drawRect(screen_rect)

        # glass gradient: bright top-left corner sweeping to near-black at the
        # lower-right, plus a diagonal reflection streak.
        glass = QLinearGradient(QPointF(-7.5, -23.6), QPointF(7.5, -13.6))
        glass.setColorAt(0.0, _c((10, 22, 16)))
        glass.setColorAt(0.45, _c((4, 12, 9)))
        glass.setColorAt(1.0, _c((0, 6, 4)))
        p.setBrush(QBrush(glass))
        p.drawRect(screen_rect)
        glass_hi = QLinearGradient(QPointF(-8.0, -21.0), QPointF(2.0, -25.0))
        glass_hi.setColorAt(0.0, _c((120, 190, 160, 0)))
        glass_hi.setColorAt(0.5, _c((150, 215, 185, 26)))
        glass_hi.setColorAt(1.0, _c((255, 255, 255, 46)))
        p.setBrush(QBrush(glass_hi))
        p.drawRect(screen_rect)

        # Eyes: two acid-lime squares when awake, dimmed closed arcs when sleeping.
        working = self._state == "working"
        if is_sleeping:
            pulse = 0.25 + 0.2 * math.sin(self._frame * 0.027)
            for ex in (-1.9, 1.9):
                halo = QRadialGradient(QPointF(ex, -18.7), 2.5)
                halo.setColorAt(0.0, _c((184, 255, 0, int(18 + 30 * pulse))))
                halo.setColorAt(1.0, _c((184, 255, 0, 0)))
                p.setBrush(QBrush(halo))
                p.drawEllipse(QRectF(ex - 2.5, -21.2, 5.0, 5.0))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(_c((184, 255, 0, int(165 + 70 * pulse))), 0.78, Qt.SolidLine, Qt.RoundCap))
            for ex in (-1.9, 1.9):
                lid = QPainterPath()
                lid.moveTo(QPointF(ex - 1.2, -18.9))
                lid.quadTo(QPointF(ex, -17.95), QPointF(ex + 1.2, -18.9))
                p.drawPath(lid)
            p.setPen(Qt.NoPen)
        else:
            eye_glow = (255, 255, 255, 205) if working else (188, 255, 40, 165)
            if working:
                pulse = 0.5 + 0.5 * math.sin(self._frame * 0.12)
            else:
                pulse = 0.35
            for ex in (-1.7, 1.7):
                halo = QRadialGradient(QPointF(ex, -19.0), 3.0)
                halo.setColorAt(0.0, _c((184, 255, 0, int(24 + 66 * pulse))))
                halo.setColorAt(1.0, _c((184, 255, 0, 0)))
                p.setBrush(QBrush(halo))
                p.drawEllipse(QRectF(ex - 3.0, -22.0, 6.0, 6.0))
            for ex in (-1.7, 1.7):
                eye = QRectF(ex - 0.95, -20.45, 1.9, 2.5)
                eye_grad = QLinearGradient(QPointF(0.0, -20.05), QPointF(0.0, -17.05))
                eye_grad.setColorAt(0.0, _c("#eaffb0"))
                eye_grad.setColorAt(0.6, _c(ACID))
                eye_grad.setColorAt(1.0, _c("#7fbf00"))
                p.setBrush(QBrush(eye_grad))
                p.drawRoundedRect(eye, 0.3, 0.3)
                p.setBrush(_c(eye_glow))
                p.drawRoundedRect(eye.adjusted(0.24, 0.2, -0.26, -1.55), 0.14, 0.14)
        p.restore()
        p.setPen(Qt.NoPen)

        # --- Ear pods: rounded blocks hanging off both sides of the head ---
        for side in (-1, 1):
            pod_rect = QRectF(side * 9.6 - (2.3 if side > 0 else -0.0) if False else
                              (side * 9.6 - 2.3 if side > 0 else -9.6 - 0.0), -20.4, 2.3, 4.6)
            # QRectF can't be mirrored, so build the pod off the head edge:
            # left pod ends at -9.6, right pod starts at +9.6.
            pod_x = 9.6 if side > 0 else -11.9
            pod_rect = QRectF(pod_x, -20.4, 2.3, 4.6)
            _box(pod_rect, 0.9, malachite_dark, seam_pen, 0.5)

        # --- Under-head occlusion on the body (head is drawn last) ---
        _occluded = QPainterPath(head)
        p.save()
        p.setClipPath(body)
        for k, alpha in enumerate((70, 40, 20)):
            off = 1.0 + k * 0.6
            p.setBrush(_c((2, 20, 14, alpha)))
            p.drawPath(_occluded.translated(0.0, 3.4 - off * 0.4 + hy - y))
        p.restore()
        p.setPen(Qt.NoPen)

        # Screen glow spills onto the top of the body while working.
        if self._state == "working":
            p.save()
            p.setClipPath(body)
            spill = QLinearGradient(QPointF(0.0, -12.6 + y), QPointF(0.0, -9.4 + y))
            spill.setColorAt(0.0, _c((184, 255, 0, int(14 + 22 * pulse))))
            spill.setColorAt(1.0, _c((184, 255, 0, 0)))
            p.setBrush(QBrush(spill))
            p.drawRect(QRectF(-4.6, -12.8 + y, 9.2, 4.4))
            p.restore()
            p.setPen(Qt.NoPen)

        p.restore()
        p.restore()

    # --- CASE ARMOR (PERMISSION STATE) ---
    def _rgb_neon(self, t, alpha=255, lightness=0.58):
        # The rim runs the full spectrum, so the colour is computed per segment
        # instead of read from the malachite palette.
        r, g, b = hsv_to_rgb(t % 1.0, 1.0, lightness)
        return _c((int(r * 255), int(g * 255), int(b * 255), alpha))

    def _draw_armored_flight_rafiq(self, p, s):
        # The same bot as _draw_white_inflatable_rafiq, cased in mid-grey
        # armour: same green lamp, now behind a smoked lens in the chest, same
        # arms, now with darker plates and glowing knuckles, plus the exposed
        # coil bundle on the crown. Everything else is shaped the way the
        # malachite form is - stacked rounded boxes with gradients and parts
        # shading each other - so the two forms read as one character and not
        # as a different robot that happens to share a head.
        is_waddling = True
        waddle_freq = 0.05
        phase = math.sin(self._frame * waddle_freq)
        waddle = phase * 0.05
        bounce = abs(phase) * -1.0
        y = bounce + math.sin(self._frame * 0.05) * 0.35
        head_lag = math.sin(self._frame * 0.05 - 0.7) * 0.34
        head_tilt = phase * 3.4
        # Offset into the spectrum, rotated slowly, so he does not change
        # colour the moment you look: this is the "waiting" blink rate.
        blink = 0.5 + 0.5 * math.sin(self._frame * 0.14)

        CASING_LIT = (58, 150, 112)
        CASING_MID = (28, 104, 76)
        CASING_LOW = (12, 58, 42)
        CASING_BASE = (8, 38, 28)

        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(s, s)
        self._draw_ground_shadow(p)
        p.rotate(waddle * 57.2958)
        p.setPen(Qt.NoPen)

        shade = (4, 26, 18)

        def _armor(rect, radius, top, bottom, focus=(-0.34, -0.4), base=CASING_BASE):
            g = QRadialGradient(QPointF(rect.x() + rect.width() * (0.5 + focus[0]),
                                        rect.y() + rect.height() * (0.5 + focus[1])),
                                max(rect.width(), rect.height()) * 0.78)
            g.setColorAt(0.0, _c(top))
            g.setColorAt(0.5, _c(bottom))
            g.setColorAt(1.0, _c(base))
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            p.setBrush(QBrush(g))
            p.drawPath(path)
            return path

        # --- Legs: cased shins with a lit toe cap ---
        lift_l = max(0.0, phase) * 1.4
        lift_r = max(0.0, -phase) * 1.4
        for side, lift in ((-1, lift_l), (1, lift_r)):
            x = side * 3.3
            shin_rect = QRectF(x - 2.1, -5.5 + y - lift, 4.2, 5.7)
            shin = _armor(shin_rect, 1.7, "#4fae86", "#1d6b4f")
            p.save()
            p.setClipPath(shin)
            # a bright cap where the light lands, a dark side wall, and the
            # body's contact shade along the top
            cap = QLinearGradient(QPointF(x - 2.1, 0.0), QPointF(x + 2.1, 0.0))
            cap.setColorAt(0.0, _c((176, 236, 208, 95)))
            cap.setColorAt(0.45, _c((176, 236, 208, 0)))
            cap.setColorAt(1.0, _c(shade + (150,)))
            p.setBrush(QBrush(cap))
            p.drawRect(shin_rect)
            cap2 = QLinearGradient(QPointF(0.0, shin_rect.y()), QPointF(0.0, shin_rect.y() + 2.4))
            cap2.setColorAt(0.0, _c(shade + (120,)))
            cap2.setColorAt(1.0, _c(shade + (0,)))
            p.setBrush(QBrush(cap2))
            p.drawRect(shin_rect)
            p.restore()
            p.setPen(Qt.NoPen)

        # --- Body: armour block, weighted the way the belly is ---
        body_rect = QRectF(-4.8, -13.0 + y, 9.6, 11.6)
        body = _armor(body_rect, 3.8, "#5cbb90", "#1f7154")
        p.save()
        p.setClipPath(body)
        top_light = QLinearGradient(QPointF(0.0, body_rect.y()), QPointF(0.0, body_rect.y() + 5.2))
        top_light.setColorAt(0.0, _c((198, 244, 220, 110)))
        top_light.setColorAt(1.0, _c((198, 244, 220, 0)))
        p.setBrush(QBrush(top_light))
        p.drawRect(body_rect)
        wall = QLinearGradient(QPointF(1.4, 0.0), QPointF(4.8, 0.0))
        wall.setColorAt(0.0, _c(shade + (0,)))
        wall.setColorAt(1.0, _c(shade + (140,)))
        p.setBrush(QBrush(wall))
        p.drawRect(QRectF(1.2, body_rect.y() - 1.0, 4.6, body_rect.height() + 2.0))
        # shoulder seam + vent slots
        p.setPen(QPen(_c(shade + (110,)), 0.26))
        p.drawLine(QPointF(-3.4, -9.6 + y), QPointF(3.4, -9.6 + y))
        p.setPen(Qt.NoPen)
        p.setBrush(_c(shade + (150,)))
        for i in range(3):
            p.drawRoundedRect(QRectF(-1.5 + i * 1.05, -6.6 + y, 0.7, 2.1), 0.28, 0.28)
        p.restore()
        p.setPen(Qt.NoPen)

        # --- Chest lamp: same lit port as the malachite form, behind smoked glass ---
        px, py = 0.0, -9.0 + y
        lamp_g = QRadialGradient(QPointF(px - 0.5, py - 0.6), 7.0)
        lamp_g.setColorAt(0.0, _c((90, 240, 175, int(90 + 70 * blink))))
        lamp_g.setColorAt(1.0, _c((0, 168, 107, 0)))
        p.setBrush(QBrush(lamp_g))
        p.drawEllipse(QRectF(px - 7.0, py - 7.0, 14.0, 14.0))
        p.setBrush(_c(shade + (140,)))
        p.drawEllipse(QRectF(px - 2.3, py - 2.1, 4.6, 4.6))
        lens = QRadialGradient(QPointF(px - 0.6, py - 0.7), 3.0)
        lens.setColorAt(0.0, _c("#cffff0"))
        lens.setColorAt(0.42, _c("#12d18d"))
        lens.setColorAt(0.82, _c("#00a86b"))
        lens.setColorAt(1.0, _c("#00563a"))
        p.setBrush(QBrush(lens))
        p.drawEllipse(QRectF(px - 1.9, py - 1.8, 3.8, 3.8))
        p.setBrush(_c((255, 255, 255, int(150 + 90 * blink))))
        p.drawEllipse(QRectF(px - 1.15, py - 1.35, 1.0, 1.0))

        # --- Arms: same stub, now a cased sleeve with a glowing knuckle ---
        swing = phase * 2.6
        for side in (-1, 1):
            ax = side * 5.9
            arm_rect = QRectF(ax - 1.75, -11.9 + y - swing * side * 0.35, 3.5, 4.4)
            arm = _armor(arm_rect, 1.4, "#54b189", "#1c684c")
            p.save()
            p.setClipPath(arm)
            arm_edge = QLinearGradient(QPointF(ax - 1.75, 0.0), QPointF(ax + 1.75, 0.0))
            arm_edge.setColorAt(0.0, _c((186, 240, 214, 85)))
            arm_edge.setColorAt(0.5, _c((186, 240, 214, 0)))
            arm_edge.setColorAt(1.0, _c(shade + (150,)))
            p.setBrush(QBrush(arm_edge))
            p.drawRect(arm_rect)
            p.restore()
            p.setPen(Qt.NoPen)

        # --- Head: same big rounded box, now cased ---
        hy = y + head_lag
        p.save()
        p.translate(0.0, hy)
        p.rotate(head_tilt)

        # Coil bundle tucked into the crown, drawn first so the shell traps it
        bundle = QPainterPath()
        bundle.addRoundedRect(QRectF(-6.6, -25.9, 13.2, 4.2), 1.4, 1.4)
        p.setBrush(_c((8, 30, 22)))
        p.drawPath(bundle)
        p.save()
        p.setClipPath(bundle)
        for i in range(6):
            x = -6.0 + i * 2.2
            strand = QLinearGradient(QPointF(0.0, -25.9), QPointF(0.0, -21.7))
            strand.setColorAt(0.0, _c((44, 116, 88)))
            strand.setColorAt(0.55, _c((26, 84, 62)))
            strand.setColorAt(1.0, _c((10, 40, 30)))
            p.setBrush(QBrush(strand))
            p.drawRoundedRect(QRectF(x, -26.0, 1.0, 4.4), 0.42, 0.42)
        p.restore()
        p.setPen(Qt.NoPen)

        head_rect = QRectF(-9.8, -25.6, 19.6, 13.8)
        head = _armor(head_rect, 3.9, "#63c096", "#20755a", focus=(-0.4, -0.5), base=(8, 40, 30))
        p.save()
        p.setClipPath(head)
        helm_top = QLinearGradient(QPointF(0.0, head_rect.y()), QPointF(0.0, head_rect.y() + 6.4))
        helm_top.setColorAt(0.0, _c((206, 248, 226, 120)))
        helm_top.setColorAt(1.0, _c((206, 248, 226, 0)))
        p.setBrush(QBrush(helm_top))
        p.drawRect(head_rect)
        helm_wall = QLinearGradient(QPointF(1.8, 0.0), QPointF(9.8, 0.0))
        helm_wall.setColorAt(0.0, _c(shade + (0,)))
        helm_wall.setColorAt(1.0, _c(shade + (150,)))
        p.setBrush(QBrush(helm_wall))
        p.drawRect(QRectF(1.6, head_rect.y() - 1.0, 9.2, head_rect.height() + 2.0))
        helm_lip = QLinearGradient(QPointF(0.0, -15.2), QPointF(0.0, -11.8))
        helm_lip.setColorAt(0.0, _c(shade + (0,)))
        helm_lip.setColorAt(1.0, _c(shade + (170,)))
        p.setBrush(QBrush(helm_lip))
        p.drawRect(QRectF(-10.2, -15.4, 20.4, 4.0))
        # edge highlight along the crown, the same glint trick as the malachite form
        p.setBrush(Qt.NoBrush)
        glint = QLinearGradient(QPointF(-7.6, -24.4), QPointF(2.6, -21.8))
        glint.setColorAt(0.0, _c((255, 255, 255, 150)))
        glint.setColorAt(1.0, _c((255, 255, 255, 0)))
        p.setPen(QPen(QBrush(glint), 0.7, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(-7.2, -23.7), QPointF(2.0, -23.7))
        # side sensor puck
        p.setBrush(_c(shade + (120,)))
        p.drawEllipse(QRectF(8.9, -21.6, 2.8, 2.8))
        p.setBrush(_c((78, 164, 128)))
        p.drawEllipse(QRectF(9.5, -21.0, 1.6, 1.6))
        p.restore()
        p.setPen(Qt.NoPen)

        # --- Screen: the malachite screen, dark, with the neon rim now inset ---
        screen_rect = QRectF(-7.7, -23.8, 15.4, 10.2)
        screen = QPainterPath()
        screen.addRoundedRect(screen_rect, 2.6, 2.6)
        p.setBrush(_c((3, 10, 7)))
        p.drawPath(screen)

        p.save()
        p.setClipPath(screen)
        well = QLinearGradient(QPointF(0.0, screen_rect.y()), QPointF(0.0, screen_rect.bottom()))
        well.setColorAt(0.0, _c((0, 10, 7, 235)))
        well.setColorAt(0.45, _c((0, 14, 9, 95)))
        well.setColorAt(0.8, _c((0, 14, 9, 45)))
        well.setColorAt(1.0, _c((0, 10, 7, 200)))
        p.setBrush(QBrush(well))
        p.drawRect(screen_rect)
        glass = QLinearGradient(QPointF(screen_rect.x(), screen_rect.y()), QPointF(screen_rect.right(), screen_rect.bottom()))
        glass.setColorAt(0.0, _c((8, 18, 13)))
        glass.setColorAt(0.5, _c((3, 10, 7)))
        glass.setColorAt(1.0, _c((0, 5, 3)))
        p.setBrush(QBrush(glass))
        p.drawRect(screen_rect)
        streak = QLinearGradient(QPointF(screen_rect.x() - 2.0, screen_rect.bottom()), QPointF(screen_rect.right(), screen_rect.y()))
        streak.setColorAt(0.0, _c((255, 255, 255, 0)))
        streak.setColorAt(0.7, _c((255, 255, 255, 12)))
        streak.setColorAt(1.0, _c((255, 255, 255, 34)))
        p.setBrush(QBrush(streak))
        p.drawRect(screen_rect)
        p.restore()
        p.setPen(Qt.NoPen)

        # Neon rim: an inset frame, so only a thin edge shows. Two passes -
        # the glow and the core - drawn as short sub-segments along the four
        # edges, because setting one pen colour and redrawing the whole path
        # just overdraws it and leaves the frame in whichever colour came last.
        # This has to sit inside the already scaled painter: the outer scale is
        # applied again here, so offsets are kept in screen-independent units.
        ex0, ey0 = screen_rect.left() + 0.35, screen_rect.top() + 0.35
        ex1, ey1 = screen_rect.right() - 0.35, screen_rect.bottom() - 0.35
        corners = ((ex0, ey0), (ex1, ey0), (ex1, ey1), (ex0, ey1))
        edges = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
        total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in edges)
        spin = (self._frame * RIM_SPIN) % 1.0
        p.setBrush(Qt.NoBrush)
        for width, alpha, light in ((2.0, 46, 0.5), (0.85, 245, 0.6)):
            travelled = 0.0
            for a, b in edges:
                seg_len = math.hypot(b[0] - a[0], b[1] - a[1])
                steps = max(2, int(seg_len / 0.3))
                for i in range(steps):
                    f0, f1 = i / steps, (i + 1) / steps
                    t = spin + (travelled + seg_len * f0) / total
                    p.setPen(QPen(self._rgb_neon(t, alpha, light), width, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(QPointF(a[0] + (b[0] - a[0]) * f0, a[1] + (b[1] - a[1]) * f0),
                               QPointF(a[0] + (b[0] - a[0]) * f1, a[1] + (b[1] - a[1]) * f1))
                travelled += seg_len
        p.setPen(Qt.NoPen)

        # the two dot eyes, inside the smoked glass, drawn last so nothing
        # washes them out. Acid lime, matching the malachite form's eyes, with
        # a soft bloom so they read as lit rather than painted on.
        for ex in (-1.95, 1.95):
            dot_c = QPointF(ex, screen_rect.center().y() + 0.1)
            bloom = QRadialGradient(dot_c, 2.4)
            bloom.setColorAt(0.0, _c((184, 255, 0, 90)))
            bloom.setColorAt(1.0, _c((184, 255, 0, 0)))
            p.setBrush(QBrush(bloom))
            p.drawEllipse(QRectF(dot_c.x() - 2.4, dot_c.y() - 2.4, 4.8, 4.8))
            eye_grad = QLinearGradient(QPointF(dot_c.x(), dot_c.y() - 0.9), QPointF(dot_c.x(), dot_c.y() + 0.9))
            eye_grad.setColorAt(0.0, _c("#eaffb0"))
            eye_grad.setColorAt(0.6, _c("#b8ff00"))
            eye_grad.setColorAt(1.0, _c("#7fbf00"))
            p.setBrush(QBrush(eye_grad))
            p.drawEllipse(QRectF(dot_c.x() - 0.78, dot_c.y() - 0.84, 1.56, 1.68))
            p.setBrush(_c((255, 255, 255, 170)))
            p.drawEllipse(QRectF(dot_c.x() - 0.5, dot_c.y() - 0.6, 0.46, 0.46))

        p.restore()
        p.restore()

