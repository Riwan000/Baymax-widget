// The time of day, Eco mode, and the shapes built in Blender.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { SUNRISE, SUNSET, daylight, hoursOf } from "../../companion/dashboard/static/world/daylight.js";
import { ecoWanted } from "../../companion/dashboard/static/world/eco.js";
import { pathDistance } from "../../companion/dashboard/static/world/ground.js";
import { slotPlace } from "../../companion/dashboard/static/world/layout.js";
import { grassSpots } from "../../companion/dashboard/static/world/meadow.js";
import { parseGlb } from "../../companion/dashboard/static/world/models.js";

const WORLD = new URL("../../companion/dashboard/static/world/", import.meta.url);
const HOURS = Array.from({ length: 24 * 20 }, (_, i) => i / 20);

test("the clock is read in the PC's own time", () => {
  assert.equal(hoursOf(new Date(2026, 11, 24, 18, 30, 0)), 18.5);
});

test("the sun is up by day, the moon by night, and never below the ground", () => {
  for (const hour of HOURS) {
    const now = daylight(hour);
    assert.equal(now.isDay, hour >= SUNRISE && hour < SUNSET, `at ${hour}`);
    assert.ok(now.direction[1] >= -1e-9, `at ${hour}`);
    assert.ok(Math.abs(Math.hypot(...now.direction) - 1) < 1e-9, `at ${hour}`);
  }
});

test("the light changes smoothly, sunrise, sunset and midnight included", () => {
  for (const hour of HOURS) {
    const before = daylight(hour);
    const after = daylight((hour + 0.05) % 24);
    for (const key of ["top", "horizon", "below", "cloud", "light", "sky", "ground"]) {
      before[key].forEach((value, i) => {
        assert.ok(value >= 0 && value <= 1, `${key} at ${hour}`);
        assert.ok(Math.abs(value - after[key][i]) < 0.09, `${key} jumps at ${hour}`);
      });
    }
    assert.ok(Math.abs(before.power - after.power) < 0.3, `power jumps at ${hour}`);
  }
});

test("stars are out at midnight and gone at noon", () => {
  assert.ok(daylight(0).stars > 0.9);
  assert.equal(daylight(12).stars, 0);
});

test("Eco follows the battery until the user has chosen", () => {
  assert.equal(ecoWanted({ choice: null, onBattery: true }), true);
  assert.equal(ecoWanted({ choice: null, onBattery: false }), false);
  assert.equal(ecoWanted({ choice: false, onBattery: true }), false);
  assert.equal(ecoWanted({ choice: true, onBattery: false }), true);
});

const read = name => {
  const file = readFileSync(new URL(name, WORLD));
  return parseGlb(file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength));
};

for (const [name, radius] of [["small", 24], ["medium", 42], ["large", 66]]) {
  test(`the ${name} island is flat where buildings stand, and nothing pokes through`, () => {
    const shapes = read(`island-${name}.glb`);
    assert.deepEqual([...shapes.keys()].sort(), [`${name}-grass`, `${name}-rock`, `${name}-shore`]);
    const grass = shapes.get(`${name}-grass`).attributes;
    assert.ok(grass.color && grass.normal);
    let reach = 0;
    for (let i = 0; i < grass.position.count; i++) {
      const away = Math.hypot(grass.position.getX(i), grass.position.getZ(i));
      reach = Math.max(reach, away);
      if (away < radius * 0.999) assert.ok(Math.abs(grass.position.getY(i)) < 1e-4 || grass.position.getY(i) < -0.5);
    }
    assert.ok(reach > radius);
    const shore = shapes.get(`${name}-shore`).attributes.position;
    for (let i = 0; i < shore.count; i++) assert.ok(Math.hypot(shore.getX(i), shore.getZ(i)) > radius - 2.5, "in the way of a plot");
    const rock = shapes.get(`${name}-rock`).attributes.position;
    for (let i = 0; i < rock.count; i++) assert.ok(rock.getY(i) < 0, "rock above the grass");
  });
}

test("grass keeps off the plaza, the paths and the plots in use", () => {
  const slots = [0, 1, 2, 3, 4, 5];
  const spots = grassSpots(24, slots);
  assert.ok(spots.length > 1000);
  for (const [x, z] of spots) {
    assert.ok(Math.hypot(x, z) > 4.6 && Math.hypot(x, z) < 24, "on the plaza or off the land");
    assert.ok(pathDistance(x, z) > 0, "on a path");
    // Where a building and its workers are.
    for (const place of slots.map(slotPlace)) assert.ok(Math.hypot(x - place.x, z - place.z) > 3.9, "in a yard");
  }
  assert.ok(grassSpots(24, []).length > spots.length, "an empty plot is meadow");
  assert.deepEqual(grassSpots(24, slots), spots, "the same after a reload");
});

test("there is a limit to the grass, however large the island", () => {
  assert.ok(grassSpots(90, []).length <= 12000);
});

test("paths run between the plots, never through one", () => {
  for (let slot = 0; slot < 100; slot++) {
    const { x, z } = slotPlace(slot);
    assert.ok(pathDistance(x, z) > 3, `through plot ${slot}`);
  }
});

test("something that is not a .glb file is refused", () => {
  assert.throws(() => parseGlb(new ArrayBuffer(64)), /not a .glb/);
});
