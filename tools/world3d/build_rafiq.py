"""Builds the robots of Rafiq World as rafiq.glb: the taskbar companion, made light.

    blender -b --factory-startup --python tools/world3d/build_rafiq.py

The measurements are those of the model his taskbar frames are rendered from.
That one has 61,000 triangles, most of them in curves too fine to see from the
World's camera, and a world can hold dozens of robots. So he is modelled again
with fewer steps per curve, instead of being thinned out by a modifier, which
leaves dents in shapes this smooth.

Each joint is stored as two shapes. "-shell" holds only light and dark, and the
page paints it in the colour of the tool; "-fixed" (metal, rubber, lights) keeps
its own colours. One unit here is one of the character's units, front is -Y.
"""

import math
from pathlib import Path
import random
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parents[2] / "companion" / "dashboard" / "static" / "world"
CORNER_STEPS = 4
EDGE_STEPS = 3
LATHE_STEPS = 14
BALL_STEPS = 5
AO_RAYS = 96
AO_REACH = 5.0
AO_DEPTH = 0.75

HEAD_Z = 19.9
HEAD_FRONT = -6.5
SCREEN_W, SCREEN_H = 24 * 0.61, 16 * 0.61
SCREEN_BULGE = 1.25
SCREEN_STEPS = 4
ARM_X = 6.2
LEG_X = 2.6
# Where each joint turns. rafiq.js has the same numbers, but counted from the joint each hangs on.
PIVOTS = {
    "body": (0, 0, 0), "head": (0, 0, 13.4), "screen": (0, 0, 13.4),
    "arm": (5.2, 0, 11.0), "fore": (ARM_X, 0, 8.4), "leg": (LEG_X, 0, 5.5),
}

SHELL = (1.0, 1.0, 1.0)
SHELL_DARK = (0.5, 0.5, 0.5)
METAL = (0.33, 0.55, 0.45)
RUBBER = (0.018, 0.058, 0.042)
GROOVE = (0.002, 0.02, 0.01)
LIGHT = (0.48, 1.0, 0.0)

pieces = []  # (joint, "shell" | "fixed" | "", colour, object)


def ring(w, h, r, y, steps=CORNER_STEPS):
    """Rounded-rectangle outline in the XZ plane at depth y."""
    r = max(0.02, min(r, w / 2 - 0.001, h / 2 - 0.001))
    points = []
    for quadrant, (sx, sz) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        cx, cz = sx * (w / 2 - r), sz * (h / 2 - r)
        for i in range(steps + 1):
            a = math.pi / 2 * (quadrant + i / steps)
            points.append((cx + r * math.cos(a), y, cz + r * math.sin(a)))
    return points


def slab(w, h, d, r, front, back, corner=CORNER_STEPS, edge_steps=EDGE_STEPS):
    """Front-to-back rings of a rounded box."""
    rings = []
    for edge, is_front in ((front, True), (back, False)):
        for i in range(edge_steps + 1):
            a = math.pi / 2 * (i / edge_steps if is_front else 1 - i / edge_steps)
            inset, deep = edge * (1 - math.sin(a)), edge * (1 - math.cos(a))
            y = -d / 2 + deep if is_front else d / 2 - deep
            rings.append(ring(w - 2 * inset, h - 2 * inset, r - inset, y, corner))
    return rings


def loft(joint, paint, rings, centre, open_back=False):
    n = len(rings[0])
    origin = Vector(centre) - Vector(PIVOTS[joint])
    verts = [Vector(p) + origin for points in rings for p in points]
    faces = [tuple(range(n))]
    if not open_back:
        faces.append(tuple(reversed(range((len(rings) - 1) * n, len(rings) * n))))
    for k in range(len(rings) - 1):
        for i in range(n):
            j = (i + 1) % n
            faces.append((k * n + i, (k + 1) * n + i, (k + 1) * n + j, k * n + j))
    mesh = bpy.data.meshes.new(joint)
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.001)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=math.radians(62))
    obj = bpy.data.objects.new(joint, mesh)
    bpy.context.collection.objects.link(obj)
    # Without this the big flat sides shade like pillows.
    obj.modifiers.new("Flat", "WEIGHTED_NORMAL").keep_sharp = True
    kind = "" if joint == "screen" else "shell" if paint in (SHELL, SHELL_DARK) else "fixed"
    pieces.append((joint, kind, paint, obj))


def box(joint, paint, w, h, d, r, edge, centre, **steps):
    loft(joint, paint, slab(w, h, d, r, edge, edge, **steps), centre)


def lathe(joint, paint, profile, centre, axis="z", steps=LATHE_STEPS):
    """Revolves (radius, position along the axis) pairs."""
    rings = []
    for radius, t in profile:
        circle = [(radius * math.cos(a), radius * math.sin(a))
                  for a in (2 * math.pi * i / steps for i in range(steps))]
        rings.append([(u, v, t) if axis == "z" else (t, u, v) for u, v in circle])
    loft(joint, paint, rings, centre)


def ball(joint, paint, radius, centre):
    angles = [math.pi * i / BALL_STEPS for i in range(BALL_STEPS + 1)]
    lathe(joint, paint, [(max(0.02, radius * math.sin(a)), -radius * math.cos(a)) for a in angles], centre, steps=10)


def hose(joint, radius, z0, z1, ribs, x):
    steps = ribs * 2
    lathe(joint, RUBBER, [(radius * (1.13 if i % 2 == 0 else 0.87), z0 + (z1 - z0) * i / steps)
                          for i in range(steps + 1)], (x, 0, 0), steps=8)


def collar(joint, paint, radius, height, centre, axis="z", steps=LATHE_STEPS):
    b, h = 0.14, height / 2
    lathe(joint, paint, [(radius - b, -h), (radius, -h + b), (radius, h - b), (radius - b, h)], centre, axis, steps)


def screen():
    """The bulging glass. Its picture is painted by the page."""
    def deep(x, z):
        fall = (1 - (2 * x / SCREEN_W) ** 2) * (1 - (2 * z / SCREEN_H) ** 2)
        return HEAD_FRONT + 0.75 - SCREEN_BULGE * max(0.0, fall)

    rings = []
    for k in range(SCREEN_STEPS + 1):
        scale = max(0.02, k / SCREEN_STEPS)
        rings.append([(x, deep(x, z), z) for x, _, z in ring(SCREEN_W * scale, SCREEN_H * scale, 2.6 * scale, 0)])
    loft("screen", SHELL, rings, (0, 0, HEAD_Z - 0.1), open_back=True)


def model():
    front = HEAD_FRONT
    well = [ring(15.0, 10.0, 2.6, front + 0.9), ring(15.0, 10.0, 2.6, front + 0.12), ring(15.25, 10.25, 2.7, front)]
    loft("head", SHELL, well + slab(19.2, 13.4, 13.0, 3.8, 1.4, 3.4, edge_steps=4), (0, 0, HEAD_Z))
    screen()
    for side in (-1, 1):
        ear = HEAD_Z - 0.6
        collar("head", METAL, 2.7, 0.7, (side * 9.75, 0, ear), "x", 16)
        box("head", SHELL_DARK, 1.9, 4.6, 4.6, 0.95, 0.85, (side * 10.95, 0, ear), corner=3, edge_steps=2)
        collar("head", METAL, 1.15, 0.4, (side * 11.95, 0, ear), "x", 10)
        collar("head", LIGHT, 0.7, 0.4, (side * 12.05, 0, ear), "x", 8)
        ball("body", METAL, 1.35, (side * 4.6, 0, 11.0))

    # One arm and one leg; the page mirrors them for the other side.
    box("arm", SHELL, 3.0, 3.0, 3.4, 1.45, 1.4, (ARM_X, 0, 11.0), corner=3, edge_steps=2)
    hose("arm", 0.85, 8.3, 10.0, 2, ARM_X)
    ball("fore", METAL, 1.05, (ARM_X, 0, 8.4))
    box("fore", SHELL, 2.9, 2.7, 3.1, 1.2, 1.1, (ARM_X, 0, 6.7), corner=3, edge_steps=2)
    collar("fore", LIGHT, 1.12, 0.35, (ARM_X, 0, 5.3), steps=10)
    small = dict(corner=2, edge_steps=1)
    box("fore", SHELL_DARK, 2.5, 2.0, 1.7, 0.85, 0.7, (ARM_X, 0, 4.4), **small)
    for offset in (-0.66, 0.66):
        box("fore", SHELL_DARK, 1.12, 1.9, 1.25, 0.55, 0.5, (ARM_X + offset, -0.1, 3.2), **small)
    box("fore", SHELL_DARK, 0.95, 1.6, 1.1, 0.46, 0.42, (ARM_X - 1.45, -0.45, 4.2), **small)

    ball("leg", METAL, 1.5, (LEG_X, 0, 5.5))
    hose("leg", 1.15, 2.6, 5.0, 2, LEG_X)
    collar("leg", METAL, 1.65, 0.6, (LEG_X, 0, 3.0), steps=10)
    box("leg", SHELL, 4.3, 2.7, 6.0, 1.3, 1.25, (LEG_X, -0.7, 1.6), corner=3)
    sole = [[(x, z, y) for x, y, z in points] for points in slab(4.7, 6.4, 0.75, 1.75, 0.3, 0.3, corner=3, edge_steps=1)]
    loft("leg", RUBBER, sole, (LEG_X, -0.7, 0.37))

    box("body", SHELL, 8.8, 5.9, 6.8, 2.7, 2.5, (0, 0, 9.9))
    lathe("body", RUBBER, [(2.2, 6.0), (2.3, 6.4), (2.3, 7.6), (2.2, 8.0)], (0, 0, 0))
    box("body", SHELL_DARK, 7.4, 2.0, 5.4, 0.98, 0.95, (0, 0, 5.95), corner=3, edge_steps=2)
    collar("body", METAL, 2.5, 0.6, (0, 0, 12.75), steps=12)
    hose("body", 1.8, 12.4, 14.2, 2, 0)
    box("body", GROOVE, 4.0, 0.3, 0.3, 0.14, 0.05, (0, -3.33, 10.2), corner=1, edge_steps=1)


def paint():
    """Stores each piece's colour per vertex, darker where he shades himself."""
    verts, faces = [], []
    for joint, _, _, obj in pieces:
        for sx in ((1, -1) if joint in ("arm", "fore", "leg") else (1,)):
            start, pivot = len(verts), Vector(PIVOTS[joint])
            whole = [v.co + pivot for v in obj.data.vertices]
            verts += [Vector((v.x * sx, v.y, v.z)) for v in whole]
            faces += [[start + i for i in p.vertices] for p in obj.data.polygons]
    tree = BVHTree.FromPolygons(verts, faces)
    rng = random.Random(5)
    rays = []
    while len(rays) < AO_RAYS:
        ray = Vector([rng.uniform(-1, 1) for _ in range(3)])
        if 0.1 < ray.length < 1:
            rays.append(ray.normalized())
    for joint, _, colour, obj in pieces:
        pivot = Vector(PIVOTS[joint])
        layer = obj.data.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
        for vertex in obj.data.vertices:
            normal = vertex.normal
            start = vertex.co + pivot + normal * 0.06
            blocked = 0.0
            for ray in rays:
                facing = ray if ray.dot(normal) > 0 else -ray
                distance = tree.ray_cast(start, facing, AO_REACH)[3]
                if distance is not None:
                    blocked += 1 - distance / AO_REACH
            open_to_sky = 1 if colour == LIGHT else 1 - AO_DEPTH * blocked / AO_RAYS
            layer.data[vertex.index].color = (*(c * open_to_sky for c in colour), 1)


def join():
    joined = []
    for name in dict.fromkeys((joint, kind) for joint, kind, *_ in pieces):
        group = [obj for joint, kind, _, obj in pieces if (joint, kind) == name]
        bpy.ops.object.select_all(action="DESELECT")
        for obj in group:
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.modifier_apply(modifier="Flat")
        bpy.context.view_layer.objects.active = group[0]
        if len(group) > 1:
            bpy.ops.object.join()
        obj = group[0]
        obj.name = obj.data.name = "-".join(filter(None, name))
        obj.data.color_attributes.active_color_index = 0
        joined.append(obj)
    return joined


def export(objects, path):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(path), export_format="GLB", use_selection=True, export_yup=True, export_texcoords=False,
        export_materials="NONE", export_vertex_color="ACTIVE", export_active_vertex_color_when_no_material=True,
        export_animations=False,
    )
    count = {obj.name: sum(len(p.vertices) - 2 for p in obj.data.polygons) for obj in objects}
    twice = sum(n for name, n in count.items() if name.split("-")[0] in ("arm", "fore", "leg"))
    print(f"BUILT {path.name}: {sum(count.values()) + twice} triangles a robot, {path.stat().st_size // 1024} KB, {count}")


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    model()
    paint()
    export(join(), OUT / "rafiq.glb")


main()
