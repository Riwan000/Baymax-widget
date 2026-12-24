"""Builds what calls for attention in Rafiq World, as .glb files: the alarm light
of a project that needs approval, and what a celebration is made of.

    blender -b --factory-startup --python tools/world3d/build_signals.py

Same conventions as build_buildings.py. The page lights, turns and tints the
pieces, so whatever does that on its own is a piece of its own.
"""

import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
from building_kit import Piece, export, rng, shade  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "companion" / "dashboard" / "static" / "world"

WHITE = (1.0, 1.0, 1.0)
IRON = (0.045, 0.05, 0.055)
CHROME = (0.62, 0.66, 0.68)
AMBER = (0.80, 0.42, 0.02)
LENS = (0.80, 0.02, 0.012)
# What gold does to the light it reflects. The page adds the reflections.
GOLD = (1.0, 0.66, 0.20)
OLD_GOLD = (0.60, 0.33, 0.08)
MARBLE = (0.70, 0.68, 0.64)
WALNUT = (0.13, 0.05, 0.02)
PINK, TEAL, CREAM, VIOLET = (0.85, 0.07, 0.24), (0.02, 0.50, 0.42), (0.95, 0.82, 0.55), (0.23, 0.08, 0.60)


def lathe(piece, colour, profile, sides=20, at=(0, 0, 0), stripes=None):
    """Turns a line of (radius, height) round the y axis. A corner sharper than
    this stays an edge; the rest is smooth. `stripes(i, j)` colours by face."""
    sharp = math.cos(math.radians(40))
    slopes = []
    for (r0, y0), (r1, y1) in zip(profile, profile[1:]):
        slopes.append(Vector((y1 - y0, r0 - r1)).normalized())

    def slope(j, corner):
        """Of the normal at one end of band j."""
        other = j + (1 if corner == j + 1 else -1)
        if 0 <= other < len(slopes) and slopes[other].dot(slopes[j]) > sharp:
            return (slopes[other] + slopes[j]).normalized()
        return slopes[j]

    for i in range(sides):
        for j in range(len(slopes)):
            corners, normals = [], []
            for turn, k in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)):
                r, y = profile[k]
                if r < 1e-6 and corners and (corners[-1] - Vector((at[0], at[1] + y, at[2]))).length < 1e-6:
                    continue
                a = math.tau * turn / sides
                n = slope(j, k)
                corners.append(Vector((at[0] + r * math.cos(a), at[1] + y, at[2] - r * math.sin(a))))
                normals.append(Vector((n.x * math.cos(a), n.y, -n.x * math.sin(a))))
            piece.face(corners, stripes(i, j) if stripes else colour, normals)


def dome(radius, y, height, steps=6):
    return [(radius * math.cos(math.pi / 2 * i / steps), y + height * math.sin(math.pi / 2 * i / steps)) for i in range(steps + 1)]


def tube(piece, colour, points, thick, sides=6):
    """A bent bar through `points`."""
    points = [Vector(p) for p in points]
    rings = []
    for i, p in enumerate(points):
        way = (points[min(i + 1, len(points) - 1)] - points[max(i - 1, 0)]).normalized()
        side = way.cross(Vector((0, 0, 1)) if abs(way.z) < 0.9 else Vector((0, 1, 0))).normalized()
        up = side.cross(way)
        rings.append([(p + n * thick, n) for n in (side * math.cos(math.tau * k / sides) + up * math.sin(math.tau * k / sides) for k in range(sides))])
    for one, two in zip(rings, rings[1:]):
        for k in range(sides):
            quad = [one[k], two[k], two[(k + 1) % sides], one[(k + 1) % sides]]
            flat = (quad[1][0] - quad[0][0]).cross(quad[2][0] - quad[0][0])
            if flat.dot(quad[0][1]) < 0:
                quad.reverse()
            piece.face([c for c, _ in quad], colour, [n for _, n in quad])


def star(piece, colour, size, thick, y, z=0.0):
    """Five points, raised to a ridge in the middle on both sides."""
    rim = [Vector((math.sin(math.tau * i / 10) * (size if i % 2 == 0 else size * 0.45), y + math.cos(math.tau * i / 10) * (size if i % 2 == 0 else size * 0.45), z)) for i in range(10)]
    for i in range(10):
        a, b = rim[i], rim[(i + 1) % 10]
        piece.face([Vector((0, y, z + thick)), b, a], colour)
        piece.face([Vector((0, y, z - thick)), a, b], colour)


# --- The alarm --------------------------------------------------------------------

def alarm():
    """A rotating beacon as on a crane or an ambulance, 0.7 high on its mount."""
    base, lens, mirror = Piece("base"), Piece("lens"), Piece("mirror")
    lathe(base, IRON, [(0.0, 0.0), (0.34, 0.0), (0.34, 0.05), (0.32, 0.07), (0.27, 0.07), (0.27, 0.10)])
    # Warning stripes round the housing.
    lathe(base, IRON, [(0.27, 0.10), (0.27, 0.20)], 24, stripes=lambda i, j: AMBER if i // 2 % 2 else IRON)
    lathe(base, CHROME, [(0.27, 0.20), (0.31, 0.21), (0.31, 0.25), (0.29, 0.26), (0.0, 0.26)], 24)
    for i in range(4):
        a = math.tau * (i + 0.5) / 4
        base.pole(CHROME, 0.022, 0.022, 0.02, 0.305 * math.cos(a), 0.07, 0.305 * math.sin(a), 6)
    # The cage that keeps the glass from being knocked off.
    with base.detail():
        for i in range(3):
            a = math.pi * i / 3
            tube(base, IRON, [(math.cos(a) * r * s, y, math.sin(a) * r * s) for r, y, s in
                              ((0.31, 0.24, 1), (0.315, 0.5, 1), (0.25, 0.66, 1), (0.12, 0.735, 1), (0, 0.75, 1),
                               (0.12, 0.735, -1), (0.25, 0.66, -1), (0.315, 0.5, -1), (0.31, 0.24, -1))], 0.012, 5)

    # Ribbed, like a real lens. The ribs also catch the sun by day.
    ribs = [(0.262 + (0.012 if i % 2 else 0.0), 0.26 + 0.035 * i) for i in range(8)]
    lathe(lens, LENS, ribs + dome(0.265, 0.51, 0.18), 24)

    # A curved mirror on a turntable, with the lamp in front of it. The page
    # turns it, and the beams with it.
    lathe(mirror, IRON, [(0.13, 0.26), (0.13, 0.29), (0.0, 0.29)], 14)
    steps = 8
    for side in (1, -1):
        for i in range(steps):
            a, b = (math.pi * (0.12 + 0.76 * (i + k) / steps) for k in (0, 1))
            points = [Vector((0.16 * math.cos(t), y, side * (0.02 - 0.12 * math.sin(t) + 0.12))) for t, y in ((a, 0.30), (b, 0.30), (b, 0.56), (a, 0.56))]
            piece_colour = WHITE if side > 0 else CHROME
            mirror.face(points if side > 0 else points[::-1], piece_colour)
            mirror.face(points[::-1] if side > 0 else points, IRON)
    lathe(mirror, WHITE, [(0.045, 0.30), (0.055, 0.36), (0.055, 0.44)] + dome(0.055, 0.44, 0.05, 3), 10)
    return [base, lens, mirror]


# --- The celebration ----------------------------------------------------------------

def podium():
    """Two round steps of marble and the cup's wooden foot, up to y = 0.9."""
    steps = Piece("podium")
    for radius, low, high in ((0.56, 0.0, 0.22), (0.43, 0.22, 0.66)):
        lathe(steps, MARBLE, [(radius, low), (radius, high - 0.02), (radius - 0.02, high), (0.0, high)], 32)
    lathe(steps, WALNUT, [(0.27, 0.66), (0.27, 0.69), (0.24, 0.71), (0.22, 0.86), (0.24, 0.88), (0.24, 0.90), (0.0, 0.90)], 28)
    return steps


def trophy():
    """A cup with two handles and a star, all metal, from y = 0.24 up. The rings
    round the podium belong to it for the same reason."""
    cup = Piece("trophy")
    for radius, y in ((0.565, 0.04 - 0.66), (0.435, 0.27 - 0.66), (0.435, 0.60 - 0.66)):
        lathe(cup, GOLD, [(radius, y), (radius + 0.012, y + 0.012), (radius + 0.012, y + 0.03), (radius, y + 0.042)], 32)
    lathe(cup, GOLD, [(0.235, 0.09), (0.245, 0.10), (0.245, 0.15), (0.235, 0.16)], 28)
    lathe(cup, GOLD, [(0.0, 0.24), (0.17, 0.24), (0.17, 0.27), (0.09, 0.31), (0.05, 0.37), (0.045, 0.43), (0.085, 0.455), (0.085, 0.485),
                      (0.045, 0.51), (0.06, 0.55), (0.16, 0.60), (0.24, 0.69), (0.28, 0.80), (0.30, 0.95), (0.315, 1.07), (0.335, 1.09), (0.335, 1.115), (0.30, 1.115)], 40)
    lathe(cup, OLD_GOLD, [(0.30, 1.115), (0.28, 0.98), (0.22, 0.78), (0.0, 0.70)], 40)
    for side in (1, -1):
        curve = [(0.30, 1.03), (0.40, 1.06), (0.485, 1.01), (0.50, 0.91), (0.45, 0.80), (0.36, 0.72), (0.27, 0.69), (0.20, 0.67)]
        tube(cup, GOLD, [(side * x, y, 0) for x, y in curve], 0.028, 8)
    star(cup, WHITE, 0.17, 0.05, 0.89, 0.285)
    star(cup, WHITE, 0.17, 0.05, 0.89, -0.285)
    return cup


def hat():
    """For a robot's head: 1 high and standing on y = 0. The page scales it."""
    cone = Piece("hat")
    high, rows, sides = 0.86, 5, 24
    colours = (PINK, CREAM, TEAL)
    profile = [(0.44 * (1 - j / rows), high * j / rows) for j in range(rows + 1)]
    lathe(cone, PINK, profile, sides, stripes=lambda i, j: colours[i // 4 % 3])
    lathe(cone, CREAM, [(0.45, -0.01), (0.49, 0.03), (0.47, 0.08), (0.42, 0.07)], sides)
    # A pompom of loose threads.
    for i in range(34):
        up = 1 - 2 * (i + 0.5) / 34
        turn, flat = i * 2.39996, math.sqrt(1 - up * up)
        out = Vector((flat * math.cos(turn), up, flat * math.sin(turn)))
        along = out.cross(Vector((0.3, 1, 0.2))).normalized()
        across = out.cross(along)
        middle = Vector((0, high, 0))
        tip = middle + out * rng.uniform(0.13, 0.17)
        for a, b in ((along, across), (across, -along), (-along, -across), (-across, along)):
            cone.face([middle + out * 0.03 + a * 0.045, middle + out * 0.03 + b * 0.045, tip], CREAM if i % 2 else PINK)
    return cone


def cannon():
    """Shoots confetti along +y, 0.95 high: a painted barrel, and its brass. The
    page tips it over."""
    gun, brass = Piece("cannon"), Piece("brass")
    profile = [(0.0, 0.0), (0.12, 0.02), (0.17, 0.08), (0.17, 0.14), (0.145, 0.15), (0.165, 0.36), (0.19, 0.58), (0.215, 0.80),
               (0.245, 0.81), (0.255, 0.85), (0.245, 0.89), (0.205, 0.89), (0.16, 0.45), (0.0, 0.42)]

    # Stripes along the barrel, as on a paper popper.
    lathe(gun, PINK, profile[4:8], 24, stripes=lambda i, j: (PINK, CREAM, VIOLET, CREAM)[i // 2 % 4])
    lathe(gun, IRON, profile[11:], 24)
    lathe(brass, GOLD, profile[:5], 24)
    lathe(brass, GOLD, profile[7:12], 24)
    return [gun, brass]


def stand():
    """What the cannon rests in: it stays level."""
    rest = Piece("stand")
    rest.box(WALNUT, 0.62, 0.09, 0.46, 0, 0, 0, edge=0.015)
    for side in (-0.25, 0.25):
        rest.box(WALNUT, 0.07, 0.34, 0.30, side, 0.09, 0, edge=0.03)
        lathe(rest, GOLD, [(0.0, 0.0), (0.05, 0.0), (0.05, 0.03), (0.0, 0.05)], 10, at=(side, 0.43, 0))
    return rest


def balloon():
    """White, for the page to tint. Its knot is at y = 0, with a string below."""
    ball = Piece("balloon")
    profile = [(0.0, -0.05), (0.05, -0.045), (0.018, 0.0), (0.05, 0.05)]
    for i in range(1, 11):
        a = math.pi * i / 11
        # Fuller at the top than at the bottom, like one filled with gas.
        profile.append((0.33 * math.sin(a) * (1 - 0.12 * math.cos(a)), 0.44 - 0.42 * math.cos(a)))
    profile.append((0.0, 0.86))
    lathe(ball, WHITE, profile, 18)
    tube(ball, (0.7, 0.7, 0.7), [(0.03 * math.sin(i * 1.3), -0.05 - 0.14 * i, 0.03 * math.cos(i * 1.7)) for i in range(7)], 0.008, 3)
    return ball


def party():
    return [podium(), trophy(), hat(), *cannon(), stand(), balloon()]


def main():
    for make in (alarm, party):
        rng.seed(8)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        pieces = make()
        # Far apart, so that they don't shade each other: the lens is clear, and
        # must not darken the mirror inside it.
        levels = {piece.name: 50 * i for i, piece in enumerate(pieces)}
        shade(pieces, levels, {})
        export(pieces, OUT / f"{make.__name__}.glb")


main()
