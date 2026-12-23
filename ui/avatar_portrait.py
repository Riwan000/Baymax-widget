"""Rafiq's head as a pixmap, for the app icon and the two headers.

The head is ui/assets/rafiq_head.png, rendered from the same Blender model as
the widget's frames (rafiq-3d/render_head.py), with the eyes enlarged because at
16px his normal ones blur into a single bar. Without that file - the same case
in which the widget itself draws him in 2D - the 2D drawing is replayed instead,
which is what the rest of this module does.

The app icon has to be the Rafiq the user actually sees, not a re-drawn
lookalike: two drawings of the same character drift apart the first time either
one is tweaked. The avatar's draw methods only ever touch the painter through
the public QPainter API, so the same code can be replayed into an offscreen
QPixmap - importing ui.avatar_window from companion.dashboard.icon does not
create a cycle (avatar_window imports neither), and the import is done lazily
inside the function so the icon module stays cheap to import on the hook side.

Character units are what the avatar draws in (about 27 tall, feet at y ~ +2),
so the pixmap size simply becomes the scale factor - one scale() call, exactly
like the widget's paintEvent does it.

The icon shows the head only. At 16px the legs and body collapse into a few
grey pixels under the screen while the head is the one part that still reads,
and the head alone fills its square instead of being a small figure floating in
a mostly empty one, which is what a taskbar button needs.
"""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

HEAD_ART_PATH = Path(__file__).resolve().parent / "assets" / "rafiq_head.png"

# Bounds of the whole avatar in character units, measured from the painted
# offscreen image: x -12.1..11.7, feet at y +2.1, crown at y -26.3. The bounds
# are the *body only* - _draw_ground_shadow is skipped for the icon, so its
# wide flat ellipse does not drag the box out to make room for a shadow that is
# invisible against a taskbar anyway.
_BODY_HALF_WIDTH = 12.4
_BODY_TOP = -26.6
_BODY_BOTTOM = 2.3

# The head plus its two ear pods, which is everything the icon keeps. The pods
# are wider than the skull (x +-11.9 against the head box's +-9.6), so they set
# the width. The bottom is the head box's own lower edge, measured from a
# render: the shell tapers to nothing by y -12.0, and the shoulders start just
# below it, so cropping here keeps the chin in and the body out - anything
# lower draws a rind of shoulder that reads as a mistake at small sizes.
_HEAD_HALF_WIDTH = 12.1
_HEAD_TOP = -26.5
_HEAD_BOTTOM = -12.0

# Fraction of the square left as margin on the tight axis. Edge-to-edge art
# reads as a cropped photo in the taskbar; a taskbar icon wants the character
# to sit inside the square with air around it, the way the old ringed icon did.
_MARGIN_FRAC = 0.07


def _head_art_pixmap(size):
    """The 3D head scaled to `size`, or None when the file is missing or damaged."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPixmap

    image = QImage(str(HEAD_ART_PATH))
    if image.isNull():
        logger.warning("%s is missing or unreadable; drawing the 2D head", HEAD_ART_PATH.name)
        return None
    return QPixmap.fromImage(
        image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    )


def _render_avatar_pixmap(size, state="waddling", frame=0, direction=1, head_only=True):
    """Draws the avatar's normal form into a transparent square QPixmap.

    The pixmap really is `size` x `size` pixels with a 1.0 ratio - not an
    oversized one labelled with a ratio. QIcon.addPixmap keeps whatever pixel
    size it is handed and ignores the ratio for its availableSizes() list, so
    oversampling here would make the app advertise a 64px "16px" icon and let
    Windows upscale it. Callers that want oversampling (the .ico writer) ask
    for a bigger size and scale the finished pixmap down themselves.

    `head_only` fits the head and its ear pods to the square instead of the whole
    body; the full-body framing is kept for anything that wants the character
    standing (it is what an icon-less context, like a store listing, would use).
    """
    if head_only:
        art = _head_art_pixmap(size)
        if art is not None:
            return art

    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QPainter, QPainterPath, QPixmap
    from PySide6.QtWidgets import QApplication

    from ui.avatar_window import AvatarWindow

    side = float(size)
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)

    if head_only:
        half_width, top, bottom = _HEAD_HALF_WIDTH, _HEAD_TOP, _HEAD_BOTTOM
    else:
        half_width, top, bottom = _BODY_HALF_WIDTH, _BODY_TOP, _BODY_BOTTOM

    unit_height = bottom - top
    unit_width = half_width * 2.0
    usable = side * (1.0 - 2.0 * _MARGIN_FRAC)
    # min() and not max(): fitting the *tighter* axis is what leaves the margin
    # on both, and a head is far wider than it is tall, so its width is the
    # constraint that decides the scale.
    scale = min(usable / unit_width, usable / unit_height)

    # top/bottom are in the character space whose origin is the foot line, so
    # the vertical centre of the drawn box is at (top + bottom) / 2 - not at
    # the origin. Placing that point at the middle of the square is what centres
    # the crop; translating by the foot line instead pushed the whole thing up
    # out of frame.
    # A throwaway window whose only job is to own the draw helpers: they read
    # self._state / self._frame for the animation phase and self._dir for the
    # facing, and never touch the widget geometry.
    avatar = AvatarWindow()
    avatar._state = state
    avatar._frame = frame
    avatar._dir = direction
    # __init__ starts a 16ms physics loop and a 3s ticker, and connects
    # screenAdded. The drawing only reads _state/_frame/_dir, so nothing here
    # needs them - but a headless instance left ticking kept firing _tick()
    # while Python collected it, and that access violation crashed the test
    # suite intermittently. Stop both the moment the helper exists.
    avatar._ticker_timer.stop()
    avatar._anim_timer.stop()

    # The body drawing lays down a contact shadow as its first act. On the
    # roaming avatar that shadow is what plants him on the taskbar; on an icon
    # it is a grey smudge inside the square, so it is suppressed for the pass
    # and restored afterwards rather than duplicated into a copy of the whole
    # draw method.
    original_shadow = avatar._draw_ground_shadow
    avatar._draw_ground_shadow = lambda _painter: None

    # Paint the whole character first, then keep only the part the icon shows.
    # Masking afterwards is deliberate: the avatar's draw method manages its
    # own clip stack (it calls save() and setClipPath() around its head and
    # screen), so an outer setClipPath is silently discarded the moment the
    # head block runs, and the body - painted first and wider than the head's
    # chin - leaked back in as a grey band under the skull. Compositing a
    # finished image cannot be undone by anything the draw method does.
    scratch = pm if not head_only else QPixmap(size, size)
    if scratch is not pm:
        scratch.fill(Qt.transparent)

    painter = QPainter(scratch)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.translate(
        side / 2.0,
        side / 2.0 - ((top + bottom) / 2.0) * scale,
    )
    painter.scale(scale, scale)
    try:
        avatar._draw_white_inflatable_rafiq(painter, 1.0)
    finally:
        avatar._draw_ground_shadow = original_shadow
        painter.end()
        avatar.close()
        # Drop the screen-change hooks too: they are bound to this throwaway
        # instance, and there is no reason to wait for its collection before
        # the app can no longer call into it.
        app = QApplication.instance()
        if app is not None:
            for signal in (app.screenAdded, app.screenRemoved):
                try:
                    signal.disconnect(avatar._on_screens_changed)
                except (RuntimeError, TypeError):
                    pass

    if head_only:
        _keep_only_head(pm, scratch, top, bottom)

    return pm


def _keep_only_head(pm, scratch, top, bottom):
    """Copies the scratch render into pm through a head-shaped mask.

    The mask is the drawing's own head geometry - the rounded skull box plus a
    rounded block per ear pod - so the pods, which the avatar paints outside
    the skull rect, are not clipped off with it.
    """
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QPainter, QPainterPath, QPixmap

    mask = QPainterPath()
    mask.addRoundedRect(QRectF(-9.6, top, 19.2, bottom - top), 3.8, 3.8)
    for pod_x in (9.6, -11.9):
        mask.addRoundedRect(QRectF(pod_x, -20.4, 2.3, 4.6), 0.9, 0.9)

    # The mask is in character units, so build it on a painter that carries the
    # same transform the scratch render used. drawPixmap is then called with the
    # identity-ish mapping that puts scratch's own pixels back where they were:
    # one scratch pixel per destination pixel, so the transform is undone rather
    # than reapplied (applying it twice scaled the art off the canvas entirely).
    side = float(pm.width())
    unit_height = bottom - top
    usable = side * (1.0 - 2.0 * _MARGIN_FRAC)
    scale = min(usable / (_HEAD_HALF_WIDTH * 2.0), usable / unit_height)
    offset = (side / 2.0, side / 2.0 - ((top + bottom) / 2.0) * scale)

    mask_pm = QPixmap(pm.size())
    mask_pm.fill(Qt.transparent)
    mp = QPainter(mask_pm)
    mp.setRenderHint(QPainter.Antialiasing, True)
    mp.translate(*offset)
    mp.scale(scale, scale)
    mp.setPen(Qt.NoPen)
    mp.setBrush(Qt.black)
    mp.drawPath(mask)
    mp.end()

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.drawPixmap(0, 0, scratch)
    painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    painter.drawPixmap(0, 0, mask_pm)
    painter.end()
