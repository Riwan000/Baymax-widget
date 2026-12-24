"""Builds the buildings of Rafiq World as .glb files, one per project type, and the tree and the crate.

    blender -b --factory-startup --python tools/world3d/build_buildings.py -- startup client

A building is stored in storeys, which the page stacks: a project that is half
built shows half of them, and every building of a type shares the same shapes
in memory. A name ending in "-glass" holds the windows alone, two panes to a
bay and always in pairs, so the page can light up single rooms. One ending in "-fine" holds what is
only drawn up close.

Positions are the page's: x right, y up, z towards the viewer, on the plot's own
ground. Colours are linear, with the building's own shade baked in. No sun
shadow is baked, because the sun moves with the clock.
"""

import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
from building_kit import (  # noqa: E402
    CONCRETE, DEPTH, FLOOR, FRAME, GRAVEL as STONE, LEAF, PLINTH, SLAB, STEEL, WIDTH, Piece, Wall,
    cooler, export, flat_roof, planter, rng, shade, slab, solar, walls,
)

OUT = Path(__file__).resolve().parents[2] / "companion" / "dashboard" / "static" / "world"
FRONT, SIDE = DEPTH / 2, WIDTH / 2

WOOD = (0.36, 0.20, 0.095)
RENDER = (0.17, 0.30, 0.22)
LIMESTONE = (0.62, 0.55, 0.42)
BRICK = (0.36, 0.135, 0.075)
MORTAR = (0.22, 0.085, 0.05)
TILE = (0.33, 0.085, 0.045)
TIMBER = (0.17, 0.08, 0.035)
DOOR = (0.42, 0.30, 0.16)
PANEL = (0.60, 0.65, 0.66)
PLASTER = (0.74, 0.69, 0.60)
SKYLIGHT = (0.03, 0.09, 0.13)
# On each of a tree's five clumps. Two trees stand by every finished building.
LEAVES = 26
BARK = (0.10, 0.06, 0.035)


def storeys():
    pieces = []

    def storey(name):
        pieces.extend((Piece(name), Piece(f"{name}-glass")))
        return pieces[-2:]

    return pieces, storey


def ground(base, colour=STONE):
    """The plinth and a step, which fits between the docks: they begin 0.7 to
    either side."""
    base.box(colour, WIDTH + 0.44, PLINTH + 0.01, DEPTH + 0.44, 0, 0, 0, edge=0.03, cell=0.8, open_below=True)
    base.box(colour, 1.3, 0.16, 0.16, 0, 0, FRONT + 0.29, edge=0.02, open_below=True)


def tint(colour, spread=0.12):
    by = rng.uniform(1 - spread, 1 + spread)
    return tuple(c * by for c in colour)


# --- Startup: a glass tower -----------------------------------------------------

def startup():
    pieces, storey = storeys()
    top = PLINTH + FLOOR
    clear = FLOOR - SLAB

    base, glass = storey("base")
    ground(base)
    front, *others = walls(base, glass, WIDTH, DEPTH, PLINTH, clear)
    for wall, count in zip(others, (5, 6, 5)):
        wall.bays(count, panels=(2, 3) if count == 6 else ())
    # The lobby stands back behind a row of columns.
    lobby = Wall(base, glass, (-WIDTH / 2, 0, DEPTH / 2 - 0.42), (1, 0, 0), WIDTH, PLINTH, clear)
    lobby.bays(7, inset=0.0, split=0.74, fin=0.035)
    for x in (-1.6, -0.62, 0.62, 1.6):
        base.pole(CONCRETE, 0.075, 0.075, clear, x, PLINTH, DEPTH / 2 - 0.09, cap=False)
    for x in (-0.03, 0.03):
        lobby.bar(STEEL, WIDTH / 2 + x - 0.01, WIDTH / 2 + x + 0.01, 0.22, 0.55, 0.0, 0.06)
    lobby.bar(FRAME, WIDTH / 2 - 0.26, WIDTH / 2 - 0.22, 0, 0.72, 0.0, 0.06)
    lobby.bar(FRAME, WIDTH / 2 + 0.22, WIDTH / 2 + 0.26, 0, 0.72, 0.0, 0.06)
    base.box(FRAME, 1.3, 0.06, 0.8, 0, PLINTH + 0.8, DEPTH / 2 + 0.05, edge=0.015)
    for x in (-1.12, 1.12):
        planter(base, 0.62, 0.2, x, PLINTH, DEPTH / 2 + 0.1, 3)
    slab(base, top, WIDTH, DEPTH)

    for name, closed in (("floor-0", ((0,), (4,), (2, 3), (0,))), ("floor-1", ((5,), (0,), (1, 4), (4,)))):
        solid, glass = storey(name)
        for wall, count, panels in zip(walls(solid, glass, WIDTH, DEPTH, 0, clear), (6, 5, 6, 5), closed):
            wall.bays(count, panels)
        slab(solid, FLOOR, WIDTH, DEPTH)

    crown, glass = storey("crown")
    back = -0.32
    width, depth = WIDTH * 0.7, DEPTH * 0.7
    planks = 14
    for i in range(planks):
        w = (WIDTH + 0.06) / planks
        tint = rng.uniform(0.8, 1.15)
        crown.box(tuple(c * tint for c in WOOD), w - 0.018, 0.03, DEPTH + 0.06,
                  -WIDTH / 2 - 0.03 + (i + 0.5) * w, 0, 0, cell=0.6, open_below=True)
    for wall, count in zip(walls(crown, glass, width, depth, 0.03, clear - 0.03, back), (4, 4, 4, 4)):
        wall.bays(count, panels=(1, 2) if wall.out.z < -0.5 else (), split=0.74)
    slab(crown, FLOOR, width, depth, back)
    # A railing round the terrace; the name stands in the gap at the front.
    crown.small = True
    x, z = WIDTH / 2 + 0.03, DEPTH / 2 + 0.03
    for a, b in (((x, z), (x, -z)), ((x, -z), (-x, -z)), ((-x, -z), (-x, z)), ((-x, z), (-1.35, z)), ((1.35, z), (x, z))):
        long = math.dist(a, b)
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        size = (0.035, long + 0.035) if a[0] == b[0] else (long + 0.035, 0.035)
        for y in (0.17, 0.33):
            crown.box(FRAME, size[0], 0.022, size[1], middle[0], y, middle[1])
        posts = max(1, round(long / 0.6))
        for i in range(posts + 1):
            t = i / posts
            crown.box(FRAME, 0.03, 0.33, 0.03, a[0] + (b[0] - a[0]) * t, 0.02, a[1] + (b[1] - a[1]) * t)
    crown.small = False
    planter(crown, 0.24, 0.9, -1.5, 0.03, 0.55, 3)
    planter(crown, 0.24, 0.9, 1.5, 0.03, 0.55, 3)

    roof = FLOOR
    flat_roof(crown, roof, width, depth, back)
    for x in (0.62, 0.05):
        cooler(crown, x, roof, -0.95)
    for x in (-0.1, 0.5):
        solar(crown, x, roof, 0.42)
    mast = (-0.72, roof, -0.6)
    crown.pole(STEEL, 0.09, 0.09, 0.12, *mast)
    crown.pole(STEEL, 0.045, 0.012, 1.25, mast[0], roof + 0.12, mast[2], 8)
    for up, r in ((0.45, 0.13), (0.7, 0.1), (0.95, 0.07)):
        crown.pole(FRAME, r, r, 0.03, mast[0], roof + up, mast[2], 10)
    return pieces, {"floor-0": top, "floor-1": top + FLOOR, "crown": top + 2 * FLOOR}, {}


# --- No type set: a rendered block ----------------------------------------------

def default():
    pieces, storey = storeys()
    clear = FLOOR - SLAB
    base, glass = storey("base")
    ground(base)
    front, right, back, left = walls(base, glass, WIDTH, DEPTH, PLINTH, clear)
    front.masonry(RENDER, [(0.25, 0.95, 0.28, 0.8, True), (1.25, 2.15, 0, 0.82, True), (2.45, 3.15, 0.28, 0.8, True)], CONCRETE)
    for wall, count in ((right, 4), (back, 5), (left, 4)):
        wall.masonry(RENDER, wall.windows(count, 0.42, 0.28, 0.8), CONCRETE)
    base.box(FRAME, 1.2, 0.05, 0.42, 0, PLINTH + 0.88, FRONT + 0.2, edge=0.012)
    for x in (-1.1, 1.1):
        planter(base, 0.62, 0.17, x, PLINTH, FRONT + 0.11, 3)
    slab(base, PLINTH + FLOOR, WIDTH, DEPTH, reach=0.05)
    for name in ("floor-0", "floor-1"):
        solid, glass = storey(name)
        front, right, back, left = walls(solid, glass, WIDTH, DEPTH, 0, clear)
        if name == "floor-0":
            holes = front.windows(5, 0.42, 0.24, 0.8, skip=(2,))
            front.masonry(RENDER, sorted(holes + [(1.35, 2.05, 0.02, 0.82, True)]), CONCRETE)
            solid.box(CONCRETE, 1.1, 0.06, 0.3, 0, 0, FRONT + 0.15, edge=0.01)
            with solid.detail():
                for a, b in (((-0.53, 0.28), (0.53, 0.28)), ((-0.53, 0.02), (-0.53, 0.28)), ((0.53, 0.02), (0.53, 0.28))):
                    solid.beam(FRAME, (a[0], 0.36, FRONT + a[1]), (b[0], 0.36, FRONT + b[1]), 0.03)
                for i in range(12):
                    solid.box(FRAME, 0.015, 0.3, 0.015, -0.53 + i * 1.06 / 11, 0.06, FRONT + 0.28)
        else:
            front.masonry(RENDER, front.windows(5, 0.42, 0.24, 0.8), CONCRETE)
        for wall, count in ((right, 4), (back, 5), (left, 4)):
            wall.masonry(RENDER, wall.windows(count, 0.42, 0.24, 0.8), CONCRETE)
        slab(solid, FLOOR, WIDTH, DEPTH, reach=0.05)
    roof = Piece("roof")
    pieces.append(roof)
    flat_roof(roof, 0, WIDTH, DEPTH, high=0.2, reach=0.05)
    roof.box(RENDER, 0.95, 0.5, 0.8, -0.85, 0, -0.75, cell=0.5)
    roof.box(CONCRETE, 1.07, 0.06, 0.92, -0.85, 0.5, -0.75, edge=0.015)
    roof.box(FRAME, 0.3, 0.4, 0.02, -0.85, 0.02, -0.34)
    cooler(roof, 0.5, 0, -0.9)
    solar(roof, 0.2, 0, 0.55)
    solar(roof, -0.45, 0, 0.55)
    top = PLINTH + FLOOR
    return pieces, {"floor-0": top, "floor-1": top + FLOOR, "roof": top + 2 * FLOOR}, {}


# --- Client: a stone office with a portico --------------------------------------

PORTICO = 1.5


def client():
    pieces, storey = storeys()
    clear = FLOOR - SLAB
    trim = tuple(c * 1.12 for c in LIMESTONE)
    base, glass = storey("base")
    ground(base, tuple(c * 0.75 for c in LIMESTONE))
    front, right, back, left = walls(base, glass, WIDTH, DEPTH, PLINTH, clear)
    front.masonry(LIMESTONE, [(0.38, 0.8, 0.2, 0.82, True), (1.2, 2.2, 0, 0.85, True), (2.6, 3.02, 0.2, 0.82, True)], trim)
    for wall, count in ((right, 4), (back, 5), (left, 4)):
        wall.masonry(LIMESTONE, wall.windows(count, 0.4, 0.2, 0.82), trim)
    with base.detail():
        # Joints between the courses of stone; the windows' frames cover them.
        for wall in (right, back, left):
            for v in (0.1, 0.9):
                wall.bar(tuple(c * 0.6 for c in LIMESTONE), 0, wall.length, v, v + 0.015, -0.01, 0.004)
    z = FRONT + 0.1
    for x in (-1.4, -0.75, 0.75, 1.4):
        base.box(trim, 0.27, 0.07, 0.24, x, PLINTH, z, edge=0.015)
        base.pole(LIMESTONE, 0.1, 0.082, PORTICO - PLINTH - 0.13, x, PLINTH + 0.07, z, 14, cap=False)
        base.box(trim, 0.26, 0.06, 0.24, x, PORTICO - 0.06, z)
    base.box(trim, WIDTH - 0.1, 0.18, 0.36, 0, PORTICO, FRONT + 0.14, edge=0.012, cell=0.8)
    low, high, half = PORTICO + 0.18, PORTICO + 0.56, SIDE - 0.02
    near, far = FRONT + 0.27, FRONT - 0.02
    base.face([(-half, low, near), (half, low, near), (0, high, near)], LIMESTONE)
    base.face([(half, low, far), (-half, low, far), (0, high, far)], LIMESTONE)
    for way in (-1, 1):
        base.beam(trim, (way * (half + 0.04), low + 0.03, FRONT + 0.28), (0, high + 0.03, FRONT + 0.28), 0.08)
        slope = [(way * half, low, FRONT + 0.3), (0, high, FRONT + 0.3), (0, high, FRONT - 0.02), (way * half, low, FRONT - 0.02)]
        base.face(slope if way > 0 else slope[::-1], tuple(c * 0.8 for c in LIMESTONE))
    slab(base, PLINTH + FLOOR, WIDTH, DEPTH, colour=trim, reach=0.05)
    for name in ("floor-0", "floor-1"):
        solid, glass = storey(name)
        for wall, count in zip(walls(solid, glass, WIDTH, DEPTH, 0, clear), (5, 4, 5, 4)):
            wall.masonry(LIMESTONE, wall.windows(count, 0.4, 0.2, 0.82), trim)
            with solid.detail():
                for u in (0.05, wall.length - 0.05):
                    for k in range(4):
                        wall.bar(trim, u - 0.05, u + 0.05, 0.03 + k * 0.23, 0.2 + k * 0.23, 0, 0.02)
        slab(solid, FLOOR, WIDTH, DEPTH, colour=trim, reach=0.05)
    roof = Piece("roof")
    pieces.append(roof)
    roof.box(trim, WIDTH + 0.3, 0.1, DEPTH + 0.3, 0, 0, 0, edge=0.02, cell=1.2)
    with roof.detail():
        for i in range(20):
            for z in (-1, 1):
                roof.box(LIMESTONE, 0.07, 0.07, 0.07, -SIDE + 0.05 + i * (WIDTH - 0.1) / 19, -0.07, z * (FRONT + 0.09))
    flat_roof(roof, 0.1, WIDTH, DEPTH, rim=LIMESTONE, high=0.22, reach=0.06)
    roof.box(LIMESTONE, 1.2, 0.42, 0.9, -0.5, 0.1, -0.5, cell=0.6)
    roof.box(trim, 1.32, 0.07, 1.02, -0.5, 0.52, -0.5, edge=0.02)
    cooler(roof, 0.85, 0.1, -0.8)
    top = PLINTH + FLOOR
    return pieces, {"floor-0": top, "floor-1": top + FLOOR, "roof": top + 2 * FLOOR}, {}


# --- Side project: a brick workshop ---------------------------------------------

EAVES, RIDGE, REACH = 1.6, 1.25, FRONT + 0.3


def side():
    pieces, storey = storeys()
    base, glass = storey("base")
    ground(base)
    front, right, back, left = walls(base, glass, WIDTH, DEPTH, PLINTH, EAVES)
    front.masonry(BRICK, [(0.17, 0.67, 0.55, 1.1, True), (0.85, 2.55, 0, 1.12, False), (2.73, 3.23, 0.55, 1.1, True)], TIMBER)
    for wall, count in ((right, 3), (back, 4), (left, 3)):
        wall.masonry(BRICK, wall.windows(count, 0.5, 0.55, 1.1), TIMBER)
    for i in range(4):
        front.bar(tint(DOOR), 0.87, 2.53, 0.14 + i * 0.245, 0.37 + i * 0.245, -0.09, -0.04)
    with base.detail():
        for wall in (front, right, back, left):
            for k in range(6):
                v = 1.22 + k * 0.06
                wall.bar(MORTAR, 0, wall.length, v, v + 0.012, -0.01, 0.003)
        for wall in (right, back, left):
            for k in range(8):
                v = 0.04 + k * 0.06
                wall.bar(MORTAR, 0, wall.length, v, v + 0.012, -0.01, 0.003)
    for x in (-1, 1):
        for z in (-1, 1):
            base.box(TIMBER, 0.13, EAVES, 0.13, x * (SIDE - 0.03), PLINTH, z * (FRONT - 0.03))
    top = PLINTH + EAVES
    for z in (-1, 1):
        base.box(TIMBER, WIDTH + 0.08, 0.12, 0.13, 0, top - 0.12, z * FRONT)
    base.box(BRICK, 0.42, RIDGE + 0.4, 0.42, -1.05, top - 0.1, -0.75, cell=0.4)
    base.box(CONCRETE, 0.52, 0.07, 0.52, -1.05, top + RIDGE + 0.28, -0.75, edge=0.015)
    base.box(WOOD, 0.45, 0.3, 0.2, -1.2, PLINTH, FRONT + 0.1)

    rafters, roof = Piece("rafters"), Piece("roof")
    glass = Piece("roof-glass")
    pieces.extend((rafters, roof, glass))
    for i in range(5):
        x = -SIDE + 0.06 + i * (WIDTH - 0.12) / 4
        for way in (-1, 1):
            rafters.beam(TIMBER, (x, 0, way * REACH), (x, RIDGE, 0), 0.11)
        rafters.beam(TIMBER, (x, 0.45, -REACH * 0.62), (x, 0.45, REACH * 0.62), 0.07)
    rafters.beam(TIMBER, (-SIDE - 0.1, RIDGE, 0), (SIDE + 0.1, RIDGE, 0), 0.13)

    # With the roof open, one looks down on the inside of the walls.
    w, d = SIDE - 0.13, FRONT - 0.13
    corners = [(-w, d), (w, d), (w, -d), (-w, -d)]
    for i in range(4):
        (x0, z0), (x1, z1) = corners[i], corners[(i + 1) % 4]
        rafters.quad((x1, -EAVES, z1), (x0, -EAVES, z0), (x0, 0, z0), (x1, 0, z1), PLASTER, cell=0.8)

    half = SIDE + 0.04
    rows, across = 7, 9
    for way in (-1, 1):
        def on(x, t, lift=0.0):
            return Vector((x, RIDGE * t + 0.02 + lift, way * REACH * (1 - t)))
        for row in range(rows):
            low, high = row / rows, (row + 1) / rows
            for i in range(across):
                a, b = -half + i * 2 * half / across, -half + (i + 1) * 2 * half / across
                # Each row lies on the one below it.
                quad = [on(a, low, 0.07), on(b, low, 0.07), on(b, high, 0.035), on(a, high, 0.035)]
                roof.face(quad if way > 0 else quad[::-1], tint(TILE, 0.22))
            step = [on(-half, low, 0.02), on(half, low, 0.02), on(half, low, 0.07), on(-half, low, 0.07)]
            roof.face(step if way > 0 else step[::-1], tuple(c * 0.5 for c in TILE))
        under = [on(-half, 0), on(half, 0), on(half, 1), on(-half, 1)]
        roof.face(under[::-1] if way > 0 else under, TIMBER)
        for x in (-half, half):
            roof.beam(TIMBER, on(x, 0, 0.02), on(x, 1, 0.02), 0.09)
    roof.beam(tuple(c * 0.8 for c in TILE), (-half - 0.02, RIDGE + 0.06, 0), (half + 0.02, RIDGE + 0.06, 0), 0.12)
    peak = RIDGE * FRONT / REACH
    for way in (-1, 1):
        x = way * (SIDE - 0.02)
        planks = 10
        for i in range(planks):
            z0, z1 = -FRONT + i * DEPTH / planks, -FRONT + (i + 1) * DEPTH / planks
            y0, y1 = (peak * (1 - abs(z) / FRONT) for z in (z0, z1))
            board = [(x, 0, z1), (x, 0, z0), (x, y0, z0), (x, y1, z1)]
            board = [c for k, c in enumerate(board) if c not in board[:k]]
            roof.face(board if way > 0 else board[::-1], tint(WOOD, 0.2))
        start = (x + way * 0.03, 0, 0.25 * way)
        wall = Wall(roof, glass, start, (0, 0, -way), 0.5, 0.2, 0.5)
        wall.pane(0, 0.5, 0, 0.25, 0)
        wall.pane(0, 0.5, 0.25, 0.5, 0)
        for u0, u1, v0, v1 in ((-0.04, 0.54, -0.04, 0), (-0.04, 0.54, 0.5, 0.54), (-0.04, 0, 0, 0.5), (0.5, 0.54, 0, 0.5)):
            wall.bar(TIMBER, u0, u1, v0, v1, -0.03, 0.03)
    return pieces, {"rafters": top, "roof": top}, {"rafters": "roof"}


# --- Research: a low laboratory with a dome -------------------------------------

DOME = (-0.55, -0.05, 1.1)


def research():
    pieces, storey = storeys()
    height = 1.4
    clear = height - SLAB
    base, glass = storey("base")
    ground(base)
    front, right, back, left = walls(base, glass, WIDTH, DEPTH, PLINTH, clear)
    front.masonry(PANEL, [(0.15, 0.62, 0.4, 0.95, True), (0.67, 1.14, 0.4, 0.95, True), (1.3, 2.1, 0, 0.98, True),
                          (2.26, 2.73, 0.4, 0.95, True), (2.78, 3.25, 0.4, 0.95, True)])
    for wall, count in ((right, 5), (back, 6), (left, 5)):
        wall.masonry(PANEL, wall.windows(count, wall.length / count - 0.06, 0.4, 0.95))
    with base.detail():
        for wall in (right, back, left):
            for v in (0.2, 1.1):
                wall.bar(FRAME, 0, wall.length, v, v + 0.012, -0.01, 0.003)
    base.box(PANEL, 1.2, 0.07, 0.42, 0, PLINTH + 1.04, FRONT + 0.2, edge=0.02)
    slab(base, PLINTH + height, WIDTH, DEPTH, colour=PANEL)
    top = PLINTH + height
    flat_roof(base, top, WIDTH, DEPTH, rim=PANEL, high=0.14)
    x, z, radius = DOME
    base.pole(STEEL, radius + 0.08, radius + 0.08, 0.24, x, top, z, 28)
    cooler(base, 1.05, top, -1.15)
    for at in (-0.95, -0.15):
        base.pole(PANEL, 0.32, 0.32, 1.15, -SIDE - 0.62, 0.08, at, 18, cap=False)
        base.pole(STEEL, 0.36, 0.36, 0.08, -SIDE - 0.62, 0, at, 18)
        base.pole(PANEL, 0.32, 0.12, 0.13, -SIDE - 0.62, 1.23, at, 18)
        for y in (0.35, 0.95):
            base.pole(STEEL, 0.33, 0.33, 0.05, -SIDE - 0.62, y, at, 18)
    base.beam(STEEL, (-SIDE - 0.62, 0.7, -0.75), (-SIDE - 0.62, 0.7, -0.35), 0.07)
    base.beam(STEEL, (-SIDE - 0.4, 0.75, -0.95), (-SIDE, 0.75, -0.95), 0.07)

    ribs, dome = Piece("ribs"), Piece("dome")
    pieces.extend((ribs, dome))

    def on(turn, up, r):
        a, b = math.tau * turn, math.pi / 2 * up
        n = Vector((math.cos(b) * math.cos(a), math.sin(b), -math.cos(b) * math.sin(a)))
        return Vector((x, 0.24, z)) + n * r, n

    for i in range(8):
        for k in range(6):
            ribs.beam(STEEL, on(i / 8, k / 6, radius)[0], on(i / 8, (k + 1) / 6, radius)[0], 0.07)
    around, up = 24, 7
    for i in range(around):
        for k in range(up):
            ring = [on(i / around, k / up, radius), on((i + 1) / around, k / up, radius),
                    on((i + 1) / around, (k + 1) / up, radius), on(i / around, (k + 1) / up, radius)]
            if k == up - 1:
                ring.pop()
            dome.face([p for p, _ in ring], PANEL if (i // 3) % 2 else tuple(c * 0.88 for c in PANEL), [n for _, n in ring])
    with dome.detail():
        for i in range(8):
            for k in range(up):
                dome.beam(STEEL, on(i / 8, k / up, radius)[0], on(i / 8, (k + 1) / up, radius)[0], 0.025)
    return pieces, {"ribs": top, "dome": top}, {"ribs": "dome"}


# --- Portfolio: a gallery -------------------------------------------------------

def portfolio():
    pieces, storey = storeys()
    height = 1.9
    base, glass = storey("base")
    ground(base, CONCRETE)
    front, right, back, left = walls(base, glass, WIDTH, DEPTH, PLINTH, height)
    front.bays(6, split=0.8, fin=0.045)
    front.bar(PLASTER, 0, 0.12, 0, height, -0.07, 0.07, ends=False)
    front.bar(PLASTER, WIDTH - 0.12, WIDTH, 0, height, -0.07, 0.07, ends=False)
    right.masonry(PLASTER, [(0.3, 0.75, 0.15, 1.65, True), (1.95, 2.35, 0.9, 1.5, True)])
    left.masonry(PLASTER, [(0.65, 1.05, 0.9, 1.5, True), (2.25, 2.7, 0.15, 1.65, True)])
    back.masonry(PLASTER, back.windows(4, 0.4, 0.9, 1.5))
    for wall, start in ((right, 0.95), (left, 1.25)):
        with base.detail():
            for i in range(9):
                u = start + i * 0.09
                wall.bar(tint(WOOD), u, u + 0.06, 0.1, height - 0.1, 0, 0.04)
    for x in (-0.05, 0.05):
        front.bar(STEEL, SIDE + x - 0.012, SIDE + x + 0.012, 0.3, 0.85, -0.05, 0.03)
    for x in (-1.15, 1.15):
        planter(base, 0.7, 0.17, x, PLINTH, FRONT + 0.11, 4)
    deck, roof = Piece("deck"), Piece("roof")
    pieces.extend((deck, roof))
    deck.box(CONCRETE, WIDTH + 0.08, 0.12, DEPTH + 0.12, 0, 0, 0, cell=1.0)
    reach = 0.55
    wide, deep = WIDTH + 0.08, DEPTH + 0.2 + reach
    roof.box(PLASTER, wide, 0.2, deep, 0, 0, reach / 2, edge=0.02, cell=0.9)
    roof.box(WOOD, wide - 0.1, 0.02, reach + 0.05, 0, -0.02, FRONT + 0.1 + reach / 2 - 0.03, cell=0.8)
    roof.box(STONE, wide - 0.2, 0.012, deep - 0.2, 0, 0.2, reach / 2, cell=0.8, open_below=True)
    cooler(roof, -0.9, 0.2, -0.95)
    for x in (-0.1, 0.6):
        roof.box(FRAME, 0.5, 0.1, 0.5, x, 0.2, -0.95)
        roof.box(SKYLIGHT, 0.42, 0.012, 0.42, x, 0.3, -0.95)
    top = PLINTH + height
    return pieces, {"deck": top, "roof": top}, {"deck": "roof"}


# --- What stands beside them ----------------------------------------------------

def props():
    tree, crate = Piece("tree"), Piece("crate")
    crown = Vector((0, 1.15, 0))
    tree.pole(BARK, 0.095, 0.06, 0.75, 0, 0, 0, 7, cap=False)
    for turn in (0.3, 2.4, 4.4):
        tree.beam(BARK, (0, 0.6, 0), (0.33 * math.cos(turn), 1.0, 0.33 * math.sin(turn)), 0.05)
    # Clumps of loose leaves, as on the island's bushes, each round a solid heart.
    clumps = [((0, 1.28, 0), 0.40), ((0.27, 1.02, 0.12), 0.31), ((-0.25, 1.06, 0.15), 0.32), ((0.02, 1.0, -0.27), 0.33), ((-0.02, 0.98, 0.3), 0.27)]
    for middle, size in clumps:
        middle = Vector(middle)
        for i in range(LEAVES):
            up = 1 - 2 * (i + 0.5) / LEAVES
            turn, flat = i * 2.39996, math.sqrt(1 - up * up)
            out = Vector((flat * math.cos(turn), up, flat * math.sin(turn)))
            spot = middle + out * size * rng.uniform(0.78, 1.08)
            lean = (out + Vector([rng.uniform(-0.5, 0.5) for _ in range(3)])).normalized()
            along = lean.cross(Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)))).normalized()
            across = lean.cross(along)
            big = size * rng.uniform(0.38, 0.52)
            # Lit as part of the whole crown, not leaf by leaf, which glitters.
            normal = ((spot - crown).normalized() + out * 0.5).normalized()
            light = LEAF[min(2, max(0, round(up + 0.8 + rng.uniform(-0.5, 0.5))))]
            with tree.detail():
                tree.face([spot + along * big, spot + across * big * 0.8, spot - along * big, spot - across * big * 0.8], light, [normal] * 4)
        # The heart is all there is of the crown from afar, so it is nearly as big.
        tree.bush(size * 0.86, middle.x, middle.y - size * 0.6, middle.z)

    # 0.44 wide, as CRATE in pile.js, and centred on its middle.
    half, rim, deep = 0.22, 0.045, 0.018
    pale, dark = (0.46, 0.27, 0.12), (0.20, 0.105, 0.042)
    sides = [((0, 0, 1), (1, 0, 0)), ((1, 0, 0), (0, 0, -1)), ((0, 0, -1), (-1, 0, 0)), ((-1, 0, 0), (0, 0, 1)), ((0, 1, 0), (1, 0, 0))]
    for out, right in sides:
        out, right = Vector(out), Vector(right)
        up = out.cross(right)

        def at(u, v, back=0.0):
            return out * (half - back) + right * u + up * v
        inner = half - rim
        for a, b, c, d in (((-half, -half), (half, -half), (inner, -inner), (-inner, -inner)), ((half, -half), (half, half), (inner, inner), (inner, -inner)),
                           ((half, half), (-half, half), (-inner, inner), (inner, inner)), ((-half, half), (-half, -half), (-inner, -inner), (-inner, inner))):
            crate.face([at(*a), at(*b), at(*c), at(*d)], tint(dark, 0.15))
        for i in range(3):
            v0, v1 = -inner + i * 2 * inner / 3, -inner + (i + 1) * 2 * inner / 3 - 0.012
            crate.face([at(-inner, v0, deep), at(inner, v0, deep), at(inner, v1, deep), at(-inner, v1, deep)], tint(pale, 0.2))
    return [tree, crate], {"crate": -50}, {}


MAKE = {f.__name__: f for f in (startup, default, client, side, research, portfolio, props)}


def main():
    for name in sys.argv[sys.argv.index("--") + 1:]:
        # Every file comes out the same, whichever others are made with it.
        rng.seed(8)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        pieces, levels, spares = MAKE[name]()
        shade(pieces, levels, spares)
        export(pieces, OUT / f"{name}.glb")


main()
