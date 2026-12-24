"""What the buildings of Rafiq World are put together from: loose faces, walls
with windows, the shade in the corners, and the .glb file. See build_buildings.py.
"""

from contextlib import contextmanager
import math
import random

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

# As in site.js.
WIDTH, DEPTH, PLINTH, FLOOR = 3.4, 3.0, 0.3, 1.1
SLAB = 0.15
AO_RAYS = 64
AO_REACH = 1.3
AO_DEPTH = 0.85
# Real panes never hang quite straight, so each mirrors another bit of the sky.
PANE_WOBBLE = 0.035

CONCRETE = (0.60, 0.59, 0.54)
GRAVEL = (0.36, 0.36, 0.33)
STEEL = (0.36, 0.40, 0.42)
SOLAR = (0.012, 0.03, 0.09)
FRAME = (0.035, 0.042, 0.046)
BRONZE = (0.30, 0.15, 0.065)
POT = (0.12, 0.125, 0.12)
LEAF = [(0.05, 0.13, 0.025), (0.085, 0.19, 0.035), (0.13, 0.23, 0.05)]
GLASS = (0.022, 0.075, 0.09)

rng = random.Random(8)


class Piece:
    """A heap of loose faces: corners, one normal per corner, one colour."""

    def __init__(self, name):
        self.name = name
        self.faces = []
        self.small = False
        self.details = []

    @contextmanager
    def detail(self):
        """What is added inside is only drawn up close: from the far end of the
        island a railing is thinner than a pixel, and still costs its full price."""
        before, self.small = self.small, True
        yield
        self.small = before

    def face(self, corners, colour, normals=None):
        corners = [Vector(c) for c in corners]
        flat = (corners[1] - corners[0]).cross(corners[2] - corners[0]).normalized()
        (self.details if self.small else self.faces).append((corners, normals or [flat] * len(corners), colour))

    def quad(self, a, b, c, d, colour, cell=0.6):
        """Cut into cells, so that shade can fall on part of a large surface."""
        a, b, c, d = map(Vector, (a, b, c, d))
        across, along = max(1, round((b - a).length / cell)), max(1, round((d - a).length / cell))

        def at(i, j):
            u, v = i / across, j / along
            return (a * (1 - u) + b * u) * (1 - v) + (d * (1 - u) + c * u) * v

        for i in range(across):
            for j in range(along):
                self.face([at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)], colour)

    def box(self, colour, w, h, d, x, y, z, edge=0.0, cell=9.0, open_below=False):
        """(x, y, z) is the middle of the underside. `edge` cuts the top edges."""
        l, r, b, f, t, s = x - w / 2, x + w / 2, z - d / 2, z + d / 2, y + h, y + h - edge
        self.quad((l, y, f), (r, y, f), (r, s, f), (l, s, f), colour, cell)
        self.quad((r, y, b), (l, y, b), (l, s, b), (r, s, b), colour, cell)
        self.quad((r, y, f), (r, y, b), (r, s, b), (r, s, f), colour, cell)
        self.quad((l, y, b), (l, y, f), (l, s, f), (l, s, b), colour, cell)
        e = edge
        self.quad((l + e, t, f - e), (r - e, t, f - e), (r - e, t, b + e), (l + e, t, b + e), colour, cell)
        if e:
            self.face([(l, s, f), (r, s, f), (r - e, t, f - e), (l + e, t, f - e)], colour)
            self.face([(r, s, b), (l, s, b), (l + e, t, b + e), (r - e, t, b + e)], colour)
            self.face([(r, s, f), (r, s, b), (r - e, t, b + e), (r - e, t, f - e)], colour)
            self.face([(l, s, b), (l, s, f), (l + e, t, f - e), (l + e, t, b + e)], colour)
        if not open_below:
            self.quad((l, y, b), (r, y, b), (r, y, f), (l, y, f), colour, cell)

    def pole(self, colour, r0, r1, h, x, y, z, sides=10, cap=True):
        def rim(i, r, up):
            a = math.tau * i / sides
            return Vector((x + r * math.cos(a), y + up, z - r * math.sin(a))), Vector((math.cos(a), 0, -math.sin(a)))
        for i in range(sides):
            (a, na), (b, nb), (c, nc), (d, nd) = rim(i, r0, 0), rim(i + 1, r0, 0), rim(i + 1, r1, h), rim(i, r1, h)
            self.face([a, b, c, d], colour, [na, nb, nc, nd])
        if cap:
            self.face([rim(i, r1, h)[0] for i in range(sides)], colour)

    def beam(self, colour, a, b, thick):
        """A square bar from a to b, whichever way that is."""
        a, b = Vector(a), Vector(b)
        way = (b - a).normalized()
        side = way.cross(Vector((0, 1, 0)) if abs(way.y) < 0.9 else Vector((1, 0, 0))).normalized() * thick / 2
        up = side.cross(way).normalized() * thick / 2
        ring = [side + up, up - side, -side - up, side - up]
        for i in range(4):
            one, two = ring[i], ring[(i + 1) % 4]
            self.face([a + one, a + two, b + two, b + one][::-1], colour)
        self.face([a + c for c in ring], colour)
        self.face([b + c for c in ring[::-1]], colour)

    def bush(self, size, x, y, z):
        """A clump of leaves: a rough ball, lighter towards the top."""
        across, up = 7, 4
        rough = {}

        def at(i, j):
            i %= across
            a, b = math.tau * i / across, math.pi * j / up
            r = rough.setdefault((i if 0 < j < up else 0, j), rng.uniform(0.8, 1.15))
            n = Vector((math.sin(b) * math.cos(a), -math.cos(b), -math.sin(b) * math.sin(a)))
            return Vector((x, y + size * 0.7, z)) + n * r * size, n
        for i in range(across):
            for j in range(up):
                ring = [at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]
                if j == 0:
                    ring.pop(1)
                elif j == up - 1:
                    ring.pop(2)
                shade = LEAF[min(2, max(0, j - 1 + rng.choice((0, 0, 1))))]
                self.face([p for p, _ in ring], shade, [n for _, n in ring])


class Wall:
    """One side of a storey, seen from outside, `u` running to the right."""

    def __init__(self, solid, glass, start, right, length, y, height):
        self.solid, self.glass = solid, glass
        self.start, self.right = Vector(start), Vector(right)
        self.out = self.right.cross(Vector((0, 1, 0)))
        self.length, self.y, self.height = length, y, height

    def at(self, u, v, out=0.0):
        return self.start + self.right * u + Vector((0, self.y + v, 0)) + self.out * out

    def bar(self, colour, u0, u1, v0, v1, back, front, ends=True):
        """A box on the wall, without the side nobody sees. An upright one between
        two floors has no `ends` to see either."""
        p = self.at
        s = self.solid
        s.face([p(u0, v0, front), p(u1, v0, front), p(u1, v1, front), p(u0, v1, front)], colour)
        s.face([p(u1, v0, front), p(u1, v0, back), p(u1, v1, back), p(u1, v1, front)], colour)
        s.face([p(u0, v0, back), p(u0, v0, front), p(u0, v1, front), p(u0, v1, back)], colour)
        if not ends:
            return
        s.face([p(u0, v1, front), p(u1, v1, front), p(u1, v1, back), p(u0, v1, back)], colour)
        s.face([p(u0, v0, back), p(u1, v0, back), p(u1, v0, front), p(u0, v0, front)], colour)

    def ledge(self, colour, u0, u1, v0, v1, back, front):
        """A bar round a window. There are hundreds, and from above and afar only
        the front and the top of one can be seen."""
        p, s = self.at, self.solid
        s.face([p(u0, v0, front), p(u1, v0, front), p(u1, v1, front), p(u0, v1, front)], colour)
        s.face([p(u0, v1, front), p(u1, v1, front), p(u1, v1, back), p(u0, v1, back)], colour)
        with s.detail():
            s.face([p(u1, v0, front), p(u1, v0, back), p(u1, v1, back), p(u1, v1, front)], colour)
            s.face([p(u0, v0, back), p(u0, v0, front), p(u0, v1, front), p(u0, v1, back)], colour)
            s.face([p(u0, v0, back), p(u1, v0, back), p(u1, v0, front), p(u0, v0, front)], colour)

    def pane(self, u0, u1, v0, v1, out):
        lean = Vector([rng.gauss(0, PANE_WOBBLE) for _ in range(3)])
        normal = (self.out + lean).normalized()
        tint = rng.uniform(0.75, 1.25)
        p = self.at
        self.glass.face([p(u0, v0, out), p(u1, v0, out), p(u1, v1, out), p(u0, v1, out)],
                        tuple(c * tint for c in GLASS), [normal] * 4)

    def bays(self, count, panels=(), inset=0.07, split=0.68, fin=0.05):
        """Glass between upright fins, with a crossbar; `panels` are closed bays."""
        bay = self.length / count
        cross = self.height * split
        for i in range(count):
            u0, u1 = i * bay, (i + 1) * bay
            if i in panels:
                slats = 5
                self.bar(tuple(c * 0.55 for c in BRONZE), u0, u1, 0, self.height, -inset - 0.02, -inset)
                with self.solid.detail():
                    for k in range(slats):
                        u = u0 + (k + 0.5) * bay / slats
                        self.bar(BRONZE, u - 0.03, u + 0.03, 0, self.height, -inset, -inset + 0.07, ends=False)
                continue
            self.pane(u0, u1, 0, cross, -inset)
            self.pane(u0, u1, cross, self.height, -inset)
            with self.solid.detail():
                self.bar(FRAME, u0, u1, cross - 0.018, cross + 0.018, -inset, -inset + 0.035)
                self.bar(FRAME, u0, u1, 0, 0.05, -inset, -inset + 0.045)
        for i in range(count + 1):
            u = min(self.length - fin / 2, max(fin / 2, i * bay))
            self.bar(FRAME, u - fin / 2, u + fin / 2, 0, self.height, -inset, 0.045, ends=False)

    def sheet(self, colour, u0, u1, v0, v1, out=0.0):
        if u1 - u0 > 1e-4 and v1 - v0 > 1e-4:
            p = self.at
            self.solid.quad(p(u0, v0, out), p(u1, v0, out), p(u1, v1, out), p(u0, v1, out), colour, 0.8)

    def masonry(self, colour, holes, trim=None, inset=0.1, mullion=True):
        """A solid wall with openings [left, right, bottom, top, glazed], in order."""
        p, at = self.at, 0.0
        for u0, u1, v0, v1, glazed in holes:
            self.sheet(colour, at, u0, 0, self.height)
            self.sheet(colour, u0, u1, 0, v0)
            self.sheet(colour, u0, u1, v1, self.height)
            side = tuple(c * 0.85 for c in colour)
            for a, b in (((u0, v0), (u0, v1)), ((u0, v1), (u1, v1)), ((u1, v1), (u1, v0)), ((u1, v0), (u0, v0))):
                self.solid.face([p(*a, 0), p(*b, 0), p(*b, -inset), p(*a, -inset)], side)
            if glazed:
                cross = v0 + (v1 - v0) * 0.6
                self.pane(u0, u1, v0, cross, -inset)
                self.pane(u0, u1, cross, v1, -inset)
                with self.solid.detail():
                    self.bar(FRAME, u0, u1, cross - 0.016, cross + 0.016, -inset, -inset + 0.03)
                    if mullion:
                        middle = (u0 + u1) / 2
                        self.bar(FRAME, middle - 0.016, middle + 0.016, v0, v1, -inset, -inset + 0.03, ends=False)
            else:
                self.sheet(FRAME, u0, u1, v0, v1, -inset)
            if trim:
                self.ledge(trim, u0 - 0.05, u1 + 0.05, v0 - 0.06, v0, -0.02, 0.05)
                self.ledge(trim, u0 - 0.04, u1 + 0.04, v1, v1 + 0.08, -0.02, 0.03)
            at = u1
        self.sheet(colour, at, self.length, 0, self.height)

    def windows(self, count, width, bottom, top, skip=()):
        """Evenly spaced openings for `masonry`."""
        bay = self.length / count
        return [((i + 0.5) * bay - width / 2, (i + 0.5) * bay + width / 2, bottom, top, True)
                for i in range(count) if i not in skip]


def walls(solid, glass, width, depth, y, height, z=0.0):
    """Front, right, back and left."""
    w, d = width / 2, depth / 2
    return [
        Wall(solid, glass, (-w, 0, z + d), (1, 0, 0), width, y, height),
        Wall(solid, glass, (w, 0, z + d), (0, 0, -1), depth, y, height),
        Wall(solid, glass, (w, 0, z - d), (-1, 0, 0), width, y, height),
        Wall(solid, glass, (-w, 0, z - d), (0, 0, 1), depth, y, height),
    ]


def slab(piece, top, width, depth, z=0.0, colour=CONCRETE, reach=0.1):
    """The edge of a floor. Its top stays open work: the next storey stands on it."""
    piece.box(colour, width + 2 * reach, SLAB, depth + 2 * reach, 0, top - SLAB, z, edge=0.025, cell=1.2, open_below=True)


def flat_roof(piece, y, width, depth, z=0.0, floor=GRAVEL, rim=CONCRETE, high=0.1, reach=0.1):
    """Gravel inside a low wall, on top of a `slab` of the same size."""
    piece.box(floor, width + 0.02, 0.02, depth + 0.02, 0, y, z, cell=0.6, open_below=True)
    wide, deep, off = width + 2 * reach, depth + 2 * reach, reach - 0.035
    for sx, sz, w, d in ((0, 1, wide, 0.07), (0, -1, wide, 0.07), (1, 0, 0.07, deep), (-1, 0, 0.07, deep)):
        piece.box(rim, w, high, d, sx * (width / 2 + off), y, z + sz * (depth / 2 + off), edge=0.015)


def cooler(piece, x, y, z):
    piece.box(STEEL, 0.44, 0.26, 0.4, x, y + 0.05, z, edge=0.02)
    with piece.detail():
        piece.pole(FRAME, 0.15, 0.15, 0.03, x, y + 0.31, z, 12)


def solar(piece, x, y, z):
    a, b = Vector((x - 0.27, y + 0.07, z)), Vector((x + 0.27, y + 0.07, z))
    c, d = Vector((x + 0.27, y + 0.3, z - 0.54)), Vector((x - 0.27, y + 0.3, z - 0.54))
    piece.quad(a, b, c, d, SOLAR, cell=0.6)
    piece.face([d, c, c - Vector((0, 0.24, 0)), d - Vector((0, 0.24, 0))][::-1], STEEL)


def planter(piece, w, d, x, y, z, bushes):
    piece.box(POT, w, 0.2, d, x, y, z, edge=0.02)
    # From afar the bushes are one strip of green.
    piece.box(LEAF[1], w * 0.86, 0.09, d * 0.7, x, y + 0.19, z, edge=0.03, open_below=True)
    with piece.detail():
        for i in range(bushes):
            piece.bush(min(w, d) * rng.uniform(0.6, 0.76), x + ((i + 0.5) / bushes - 0.5) * w * 0.9, y + 0.17, z)


def shade(pieces, levels, spares):
    """Darkens every corner by how much of the building stands around it.
    `levels` is how high each piece stands in the finished building. `spares`
    maps what only a half-built one has to the piece that takes its place."""
    rays = []
    while len(rays) < AO_RAYS:
        ray = Vector([rng.uniform(-1, 1) for _ in range(3)])
        if 0.1 < ray.length < 1:
            rays.append(ray.normalized())
    height = {piece.name: Vector((0, levels.get(piece.name.removesuffix("-glass"), 0), 0)) for piece in pieces}
    trees = {}

    def surroundings(name):
        without = frozenset([spares[name]] if name in spares else spares)
        if without not in trees:
            verts, polygons = [], []
            for piece in pieces:
                if piece.name.removesuffix("-glass") in without:
                    continue
                # Not the details: their shade would stay behind when they go.
                for corners, *_ in piece.faces:
                    polygons.append(list(range(len(verts), len(verts) + len(corners))))
                    verts.extend(c + height[piece.name] for c in corners)
            trees[without] = BVHTree.FromPolygons(verts, polygons)
        return trees[without]

    def shaded(faces, up, tree):
        for corners, normals, colour in faces:
            middle = sum(corners, Vector()) / len(corners)
            colours = []
            for corner, normal in zip(corners, normals):
                # From just inside the face: on the very corner it would start
                # inside whatever stands next to it.
                start = corner.lerp(middle, 0.08) + up + normal * 0.012
                blocked = 0.0
                for ray in rays:
                    facing = ray if ray.dot(normal) > 0 else -ray
                    distance = tree.ray_cast(start, facing, AO_REACH)[3]
                    if distance is not None:
                        blocked += 1 - distance / AO_REACH
                light = 1 - AO_DEPTH * blocked / AO_RAYS
                colours.append(tuple(c * light for c in colour))
            yield corners, normals, colours

    for piece in pieces:
        tree = surroundings(piece.name.removesuffix("-glass"))
        piece.faces = list(shaded(piece.faces, height[piece.name], tree))
        piece.details = list(shaded(piece.details, height[piece.name], tree))


def to_blender(v):
    return (v.x, -v.z, v.y)


def as_object(name, faces):
    verts, polygons, normals, colours = [], [], [], []
    for corners, face_normals, face_colours in faces:
        polygons.append(tuple(range(len(verts), len(verts) + len(corners))))
        verts += [to_blender(c) for c in corners]
        normals += [to_blender(n) for n in face_normals]
        colours += face_colours
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], polygons)
    mesh.shade_smooth()
    mesh.normals_split_custom_set_from_vertices(normals)
    layer = mesh.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
    for i, colour in enumerate(colours):
        layer.data[i].color = (*colour, 1)
    mesh.color_attributes.active_color_index = 0
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def export(pieces, path):
    objects = []
    for piece in pieces:
        objects += [as_object(name, faces) for name, faces in
                    ((piece.name, piece.faces), (f"{piece.name}-fine", piece.details)) if faces]
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(path), export_format="GLB", use_selection=True, export_yup=True, export_texcoords=False,
        export_materials="NONE", export_vertex_color="ACTIVE", export_active_vertex_color_when_no_material=True,
        export_animations=False,
    )
    count = {obj.name: sum(len(p.vertices) - 2 for p in obj.data.polygons) for obj in objects}
    print(f"BUILT {path.name}: {sum(count.values())} triangles, {path.stat().st_size // 1024} KB, {count}")
