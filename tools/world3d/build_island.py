"""Builds the floating islands of Rafiq World as .glb files.

    blender -b --factory-startup --python tools/world3d/build_island.py -- small
    blender -b --factory-startup --python tools/world3d/build_island.py -- small --preview out.png

Names: small, medium, large (the island by how many projects it holds), islets.
One name per run, so the four can be built side by side.

Colour and corner darkening are stored per vertex. Textures would look a little
finer up close, but every one costs graphics memory that the user's own projects
need. The darkening is ambient only: the sun moves with the clock, so a baked
sun shadow would be wrong for most of the day.
"""

import math
from pathlib import Path
import random
import sys

import bpy
from mathutils import Quaternion, Vector, noise
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parents[2] / "companion" / "dashboard" / "static" / "world"
# Radius that stays flat for buildings, how deep the rock hangs, its triangles.
SIZES = {
    "small": dict(radius=24, depth=27, rock=13000, seed=3),
    "medium": dict(radius=42, depth=42, rock=17000, seed=11),
    "large": dict(radius=66, depth=56, rock=21000, seed=23),
}
AO_RAYS = 40

GRASS = [(0.085, 0.165, 0.035), (0.12, 0.215, 0.045), (0.175, 0.255, 0.06)]
GRASS_EDGE = (0.19, 0.25, 0.07)
SOIL = (0.13, 0.072, 0.038)
ROCK_TOP = (0.46, 0.325, 0.22)
ROCK_MID = (0.34, 0.25, 0.185)
ROCK_DEEP = (0.19, 0.15, 0.145)
LEAF = [(0.035, 0.08, 0.018), (0.085, 0.165, 0.032), (0.17, 0.25, 0.055)]
STONE = (0.27, 0.25, 0.22)
MOSS = (0.10, 0.15, 0.035)
# Sharper than this, an edge of rock stays an edge; the rest is worn round.
CREASE = math.radians(38)
ROOT = (0.09, 0.05, 0.035)


def mix(a, b, t):
    t = min(1.0, max(0.0, t))
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def fbm(x, y, z, octaves=4):
    return noise.fractal(Vector((x, y, z)), 1.0, 2.0, octaves)


def outline(angle, radius, seed, wobble=0.2):
    """Distance to the shore. Never inside `radius`, where buildings may stand."""
    x, y = math.cos(angle), math.sin(angle)
    bays = fbm(x * 1.3 + seed, y * 1.3, seed, 3)
    nicks = noise.noise(Vector((x * 6 + seed, y * 6, seed)))
    return radius * (1.02 + wobble * max(0.0, 0.7 + 1.5 * bays) + 0.022 * (1 + nicks))


def new_mesh(name, verts, faces, smooth):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.polygons.foreach_set("use_smooth", [smooth] * len(mesh.polygons))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def polar_faces(rings, around, flip=False):
    """Vertex 0 is the middle, then `rings` rings of `around` vertices."""
    at = lambda ring, i: 1 + ring * around + i % around
    faces = [(0, at(0, i), at(0, i + 1)) for i in range(around)]
    for ring in range(rings - 1):
        for i in range(around):
            faces.append((at(ring, i), at(ring + 1, i), at(ring + 1, i + 1), at(ring, i + 1)))
    return [tuple(reversed(face)) for face in faces] if flip else faces


def paint(obj, colour_of):
    """colour_of(face centre, face normal, vertex position) -> linear rgb."""
    mesh = obj.data
    layer = mesh.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    for face in mesh.polygons:
        for loop in face.loop_indices:
            point = mesh.vertices[mesh.loops[loop].vertex_index].co
            layer.data[loop].color = (*colour_of(face.center, face.normal, point), 1.0)


def grass(radius, seed, around, lip, rise, wobble=0.2):
    # Rings crowd at the shore, where the shape is; the middle is flat.
    flat_rings = [0.12, 0.25, 0.38, 0.5, 0.62, 0.74, 0.86, 1.0]
    verts = [(0, 0, 0)]
    for share in flat_rings:
        for i in range(around):
            a = i / around * math.tau
            verts.append((math.cos(a) * radius * share, math.sin(a) * radius * share, 0))
    # Then up a small bank, over the edge, and back under it.
    for share, height, out in ((0.4, 0.5, 0), (0.75, 1.0, 0), (1, 0.75, 0), (1, -0.1, 0.35), (1, -1, 0.1), (1, -1.1, -0.6)):
        for i in range(around):
            a = i / around * math.tau
            shore = outline(a, radius, seed, wobble)
            r = radius + (shore - radius) * share + out * lip
            bank = rise * height * (0.6 + 0.8 * noise.noise(Vector((math.cos(a) * 4, math.sin(a) * 4, seed + 5))))
            ragged = lip * (1 + 0.7 * noise.noise(Vector((math.cos(a) * 17, math.sin(a) * 17, seed + 9))))
            z = bank if height > 0 else height * ragged
            verts.append((math.cos(a) * r, math.sin(a) * r, z))
    return new_mesh("Grass", verts, polar_faces(len(flat_rings) + 6, around), True)


def rock(radius, depth, seed, target, around, lip, wobble=0.2, peaks=5):
    rng = random.Random(seed)
    spikes = [(0.0, 0.0, 1.0, 0.62)]
    for i in range(peaks):
        a = (i + rng.random() * 0.6) / peaks * math.tau
        spikes.append((math.cos(a) * rng.uniform(0.4, 0.58), math.sin(a) * rng.uniform(0.4, 0.58),
                       rng.uniform(0.42, 0.72), rng.uniform(0.3, 0.42)))
    rings = 46
    verts = [None]
    freq = 7.0 / radius
    for ring in range(rings):
        u = (ring + 1) / rings
        for i in range(around):
            a = i / around * math.tau
            shore = outline(a, radius, seed, wobble) - lip * 0.25
            x, y = math.cos(a) * u, math.sin(a) * u
            body = 0.34 * (1 - u ** 5) + 0.16 * (1 - u ** 2)
            hang = max(tall * max(0.0, 1 - math.hypot(x - sx, y - sy) / wide) ** 0.9 for sx, sy, tall, wide in spikes)
            px, py = x * shore, y * shore
            # Big chunks: every Voronoi cell hangs by its own amount.
            _, points = noise.voronoi(Vector((px * freq * 0.55, py * freq * 0.55, seed)))
            chunk = noise.cell(points[0] * 13.7)
            edge = min(1.0, (1 - u) * 7)
            z = depth * (max(body, 0.3 * body + hang * 0.85) + edge * (0.1 * chunk + 0.07 * fbm(px * freq, py * freq, seed)))
            shelf = 1 - 0.05 * edge * chunk
            verts.append((px * shelf, py * shelf, -lip * 0.5 - max(0.0, z)))
    verts[0] = (0, 0, min(v[2] for v in verts[1:around + 1]) - depth * 0.03)
    obj = new_mesh("Rock", verts, polar_faces(rings, around, flip=True), True)
    erode(obj, radius, depth, seed, lip)
    # Keeps triangles where the shape is and drops them where it is plain.
    modifier = obj.modifiers.new("Fewer", "DECIMATE")
    modifier.ratio = min(1.0, target / (around * (2 * rings - 1)))
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    obj.select_set(False)
    obj.data.set_sharp_from_angle(angle=CREASE)
    return obj


def erode(obj, radius, depth, seed, lip):
    """Gullies down the cliffs and ledges around them, as water and frost leave."""
    mesh = obj.data
    f = 9.0 / radius
    moved = []
    for vertex in mesh.vertices:
        p, n = vertex.co, vertex.normal
        steep = 1 - abs(n.z)
        gully = 1 - abs(noise.noise(Vector((p.x * f, p.y * f, p.z * f * 0.22 + seed)))) * 2
        ledge = noise.noise(Vector((p.x * f * 0.15, p.y * f * 0.15, p.z * f * 1.9 + seed)))
        lump = fbm(p.x * f * 1.7, p.y * f * 1.7, p.z * f * 1.7 + seed, 3)
        # Nothing moves right under the grass, or rock would show through it.
        free = min(1.0, max(0.0, (-p.z - lip * 0.8) / (depth * 0.09)))
        push = (-0.055 * max(0.0, gully) ** 2 * (0.3 + steep) + 0.03 * ledge * steep + 0.022 * lump) * radius
        q = p + n * push * free
        moved.append((q.x, q.y, min(q.z, -lip * 0.5)))
    for vertex, place in zip(mesh.vertices, moved):
        vertex.co = place
    mesh.update()


def boulder(name, radius, seed, position):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1)
    obj = bpy.context.object
    obj.name = name
    for vertex in obj.data.vertices:
        push = 0.75 + 0.5 * noise.noise(vertex.co * 1.3 + Vector((seed, 0, 0)))
        flat = 0.72 if vertex.co.z > 0 else 1.15
        vertex.co = Vector((vertex.co.x, vertex.co.y, vertex.co.z * flat)) * push * radius + Vector(position)
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    obj.data.set_sharp_from_angle(angle=CREASE)
    return obj


def bush(radius, seed, position):
    """Leaves as single triangles on a few lumps. Each takes its light from the
    lump and not from its own tilt, which is what makes them read as one bush."""
    rng = random.Random(seed)
    lumps = [(Vector((rng.uniform(-0.6, 0.6), rng.uniform(-0.6, 0.6), rng.uniform(0.3, 0.75))), rng.uniform(0.45, 0.7)) for _ in range(4)]
    verts, faces, normals, colours = [], [], [], []
    for i in range(330):
        middle, size = lumps[i % len(lumps)]
        out = Vector((rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0.35, 1))).normalized()
        depth = rng.uniform(0.7, 1.05)
        at = middle + out * size * depth
        if at.z < 0.02:
            continue
        face = (out + Vector([rng.uniform(-0.6, 0.6) for _ in range(3)])).normalized()
        a = face.orthogonal().normalized()
        a.rotate(Quaternion(face, rng.uniform(0, math.tau)))
        b = face.cross(a)
        leaf = rng.uniform(0.17, 0.27)
        base = len(verts)
        for x, y in ((-0.55, -0.4), (0.55, -0.4), (0, 1)):
            verts.append((at + (a * x + b * y) * leaf) * radius + Vector(position))
        faces.append((base, base + 1, base + 2))
        normals += [(out + Vector((0, 0, 0.35))).normalized()] * 3
        light = min(1.0, max(0.0, at.z * 0.75)) * (depth - 0.45) * 1.9
        tint = mix(LEAF[0], LEAF[1], light * 1.6) if light < 0.62 else mix(LEAF[1], LEAF[2], (light - 0.62) * 2.2)
        colours += [tuple(c * rng.uniform(0.85, 1.15) for c in tint)] * 3
    obj = new_mesh("Bush", verts, faces, True)
    obj.data.normals_split_custom_set(normals)
    layer = obj.data.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    for corner, colour in zip(layer.data, colours):
        corner.color = (*colour, 1.0)
    return obj


def shore_life(turf, radius, seed, stones, bushes):
    """Stones and bushes between the last plots and the edge, on the grass."""
    rng = random.Random(seed + 100)
    tree = BVHTree.FromPolygons([v.co for v in turf.data.vertices], [p.vertices for p in turf.data.polygons])
    made = []
    for i in range(stones + bushes):
        # Gathered in groups, as plants and rockfalls are.
        if i % 3 == 0:
            middle = rng.random() * math.tau
        a = middle + rng.uniform(-1, 1) * 2.6 / radius
        shore = outline(a, radius, seed)
        size = rng.uniform(0.35, 1.0) if i < stones else rng.uniform(0.75, 1.35)
        away = rng.uniform(radius + 0.3, max(radius + 0.4, shore - size - 0.5))
        at = Vector((math.cos(a) * away, math.sin(a) * away, 0))
        hit = tree.ray_cast(at + Vector((0, 0, 20)), Vector((0, 0, -1)))[0]
        if hit is None or hit.z < -0.05:
            continue
        if i < stones:
            stone = boulder("Stone", size, seed + i * 5, hit + Vector((0, 0, size * 0.12)))
            paint(stone, lambda c, n, p, z=hit.z, s=size: mix(
                tuple(v * (0.55 + 0.5 * min(1, max(0, (p.z - z) / s))) for v in STONE), MOSS,
                max(0.0, n.z - 0.35) * (0.5 + noise.noise(p * 1.4)) * 1.6))
            made.append(stone)
        else:
            made.append(bush(size, seed + i * 5, hit - Vector((0, 0, 0.08))))
    return made


def root(start, length, thick, seed):
    """A tapering strand that leaves the rock and curls as it hangs."""
    rng = random.Random(seed)
    sides, steps = 5, 9
    point = Vector(start)
    lean = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), 0)) * 0.5
    verts, faces = [], []
    for step in range(steps + 1):
        t = step / steps
        r = thick * (1 - t) ** 0.8 + 0.015
        for k in range(sides):
            a = k / sides * math.tau
            verts.append((point.x + math.cos(a) * r, point.y + math.sin(a) * r, point.z))
        sway = Vector((noise.noise(Vector((seed, t * 2.5, 0))), noise.noise(Vector((seed, 0, t * 2.5))), 0))
        point = point + (lean * (0.3 + t) + sway * 1.3 + Vector((0, 0, -1))) * (length / steps)
    for step in range(steps):
        for k in range(sides):
            a, b = step * sides + k, step * sides + (k + 1) % sides
            faces.append((a, a + sides, b + sides, b))
    return new_mesh("Root", verts, faces, True)


def join(objects, name):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    if len(objects) > 1:
        bpy.ops.object.join()
    objects[0].name = objects[0].data.name = name
    return objects[0]


def darken_corners(objects, reach):
    """Ambient occlusion: how much open air each corner sees within `reach`."""
    verts, polys = [], []
    for obj in objects:
        base = len(verts)
        verts += [v.co.copy() for v in obj.data.vertices]
        polys += [[base + i for i in p.vertices] for p in obj.data.polygons]
    tree = BVHTree.FromPolygons(verts, polys)
    rng = random.Random(1)
    rays = []
    while len(rays) < AO_RAYS:
        ray = Vector([rng.uniform(-1, 1) for _ in range(3)])
        if 0.05 < ray.length < 1:
            rays.append(ray.normalized())
    for obj in objects:
        mesh = obj.data
        layer = mesh.color_attributes["Col"]
        seen = {}
        for face in mesh.polygons:
            for loop in face.loop_indices:
                index = mesh.loops[loop].vertex_index
                normal = mesh.vertices[index].normal
                if index not in seen:
                    start = mesh.vertices[index].co + normal * reach * 0.02
                    hits = total = 0
                    for ray in rays:
                        way = ray if ray.dot(normal) > 0 else -ray
                        total += 1
                        distance = tree.ray_cast(start, way, reach)[3]
                        if distance is not None:
                            hits += 1 - distance / reach
                    seen[index] = 1 - 0.8 * hits / total
                colour = layer.data[loop].color
                layer.data[loop].color = (*(c * seen[index] for c in colour[:3]), 1.0)


def grass_colour(seed, scale):
    def colour(centre, normal, p):
        patch = 0.5 + 0.9 * fbm(p.x * 0.09 * scale, p.y * 0.09 * scale, seed, 3)
        tint = mix(GRASS[0], GRASS[1], patch * 1.6) if patch < 0.6 else mix(GRASS[1], GRASS[2], (patch - 0.6) * 2.5)
        if p.z < -0.02:
            return mix(GRASS_EDGE, SOIL, -p.z * 0.9)
        return mix(tint, GRASS_EDGE, p.z * 0.35)
    return colour


def rock_colour(seed, depth):
    def colour(centre, normal, p):
        down = -p.z / depth
        tint = mix(ROCK_TOP, ROCK_MID, down * 2.6) if down < 0.38 else mix(ROCK_MID, ROCK_DEEP, (down - 0.38) * 2)
        # From the corner's own place, never the face's: corners that agree are
        # stored once, which is what pays for the finer rock.
        bend = 0.06 * noise.noise(Vector((p.x, p.y, 0)) * (2.4 / depth))
        strata = 1 + 0.3 * noise.noise(Vector((p.x / depth, p.y / depth, down * 15 + bend * 40 + seed)))
        moss = max(0.0, noise.noise(p * (6 / depth) + Vector((seed, 0, 0)))) * max(0.0, 1 - down * 3)
        earth = 1 - (down - 0.07 - bend) / 0.05
        tint = mix(tuple(c * strata for c in tint), MOSS, moss * 1.2)
        return mix(tint, SOIL, earth)
    return colour


def add_roots(rock_obj, count, radius, longest, seed):
    rng = random.Random(seed)
    mesh = rock_obj.data
    low = [v.co for v in mesh.vertices if 0.25 * radius < math.hypot(v.co.x, v.co.y) < 0.99 * radius]
    return [root(p + Vector((0, 0, radius * 0.012)), rng.uniform(0.45, 1) * longest, rng.uniform(0.5, 1) * longest * 0.045, seed + i)
            for i, p in enumerate(rng.sample(low, count))]


def island(name, radius, depth, rock_tris, seed):
    around = 132 if radius < 60 else 168
    turf = grass(radius, seed, around, lip=1.1, rise=0.7)
    stone = rock(radius, depth, seed, rock_tris, around * 2, lip=1.1)
    strands = join(add_roots(stone, 26, radius, depth * 0.36, seed), "Roots")
    rng = random.Random(seed)
    pebbles = []
    for i in range(12):
        a = rng.random() * math.tau
        r = radius * rng.uniform(0.35, 1.0)
        pebbles.append(boulder("Pebble", rng.uniform(0.35, 1.3) * depth / 25, seed + i * 7,
                               (math.cos(a) * r, math.sin(a) * r, -depth * rng.uniform(0.75, 1.1))))
    loose = join(pebbles, "Pebbles")
    paint(turf, grass_colour(seed, 1))
    paint(stone, rock_colour(seed, depth))
    paint(loose, rock_colour(seed, depth))
    paint(strands, lambda c, n, p: ROOT)
    darken_corners([turf, stone, strands], depth * 0.3)
    life = shore_life(turf, radius, seed, stones=round(radius * 0.7), bushes=round(8 + radius * 0.4))
    return [join([turf], f"{name}-grass"), join([stone, strands, loose], f"{name}-rock"), join(life, f"{name}-shore")]


def islets():
    """Little islands that drift around the big one, each about 1 across."""
    made = []
    for i, (depth, seed) in enumerate(((1.0, 41), (1.35, 52), (0.8, 67))):
        turf = grass(1, seed, 40, lip=0.07, rise=0.05, wobble=0.28)
        stone = rock(1, depth, seed, 1100, 72, lip=0.07, wobble=0.28, peaks=2)
        strands = join(add_roots(stone, 5, 1, 0.55, seed), "Roots")
        paint(turf, lambda c, n, p, s=seed: mix(grass_colour(s, 16)(c, n, Vector((p.x, p.y, max(p.z, 0)))), SOIL, -p.z * 14))
        paint(stone, rock_colour(seed, depth))
        paint(strands, lambda c, n, p: ROOT)
        darken_corners([turf, stone, strands], 0.4)
        made += [join([turf, stone, strands], f"islet-{i}")]
    return made


def export(objects, path):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(path), export_format="GLB", use_selection=True, export_yup=True, export_texcoords=False,
        export_materials="NONE", export_vertex_color="ACTIVE", export_active_vertex_color_when_no_material=True,
        export_animations=False,
    )
    count = sum(len(p.vertices) - 2 for obj in objects for p in obj.data.polygons)
    print(f"BUILT {path.name}: {count} triangles, {path.stat().st_size // 1024} KB")


def preview(objects, path, span):
    material = bpy.data.materials.new("Preview")
    material.use_nodes = True
    tree = material.node_tree
    attribute = tree.nodes.new("ShaderNodeVertexColor")
    attribute.layer_name = "Col"
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    shader.inputs["Roughness"].default_value = 0.9
    tree.links.new(attribute.outputs[0], shader.inputs["Base Color"])
    for obj in objects:
        obj.data.materials.clear()
        obj.data.materials.append(material)
    scene = bpy.context.scene
    world = bpy.data.worlds.new("Sky")
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.35, 0.6, 0.85, 1)
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy = 4
    sun.rotation_euler = (0.7, 0.2, 0.6)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(sun)
    scene.collection.objects.link(camera)
    camera.location = Vector((0.3, -1, 0.22)) * span * 2.6
    camera.rotation_euler = (Vector((0, 0, -span * 0.25)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = 1000, 640
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    name = args[0]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if name == "islets":
        objects, span = islets(), 2.2
        target = OUT / "islets.glb"
    else:
        size = SIZES[name]
        objects, span = island(name, size["radius"], size["depth"], size["rock"], size["seed"]), size["radius"]
        target = OUT / f"island-{name}.glb"
    export(objects, target)
    if "--preview" in args:
        for i, obj in enumerate(objects if name == "islets" else []):
            obj.location.x = (i - 1) * 2.6
        preview(objects, Path(args[args.index("--preview") + 1]).resolve(), span)


main()
