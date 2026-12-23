import assert from "node:assert/strict";
import test from "node:test";

import { DOCK_Z, SPOT_X } from "../../companion/dashboard/static/world/crew.js";
import { COLUMN_GAP } from "../../companion/dashboard/static/world/layout.js";
import { CRATE, MAX_CRATES, crateCount, crateSpot } from "../../companion/dashboard/static/world/pile.js";

const all = Array.from({ length: MAX_CRATES }, (_, i) => crateSpot(i));

test("each crate after the first means twice as many tokens, up to a full pile", () => {
  assert.equal(crateCount(0), 0);
  assert.equal(crateCount(1), 1);
  assert.equal(crateCount(1999), 1);
  assert.equal(crateCount(2000), 2);
  assert.equal(crateCount(1_024_000), 11);
  assert.equal(crateCount(1e15), MAX_CRATES);
  for (const broken of [undefined, null, NaN, -5]) assert.equal(crateCount(broken), 0);
});

test("there is a place for every crate, and none share it", () => {
  assert.ok(all.every(Boolean));
  for (const [i, a] of all.entries()) {
    for (const b of all.slice(i + 1)) {
      const apart = Math.max(Math.abs(a.x - b.x), Math.abs(a.y - b.y), Math.abs(a.z - b.z));
      assert.ok(apart >= CRATE - 1e-9, "two crates overlap");
    }
  }
});

test("a crate off the ground always has crates under all of it", () => {
  all.forEach((crate, i) => {
    if (crate.y < CRATE) return;
    const under = all.slice(0, i).filter(other =>
      Math.abs(other.y + CRATE - crate.y) < 1e-9 && Math.abs(other.x - crate.x) < CRATE && Math.abs(other.z - crate.z) < CRATE);
    assert.equal(under.length, 4, `crate ${i} hangs over an edge`);
  });
});

test("the pile keeps clear of the building, the docks and the plot next door", () => {
  const PLINTH_EDGE = 1.9;
  const DOCK_DEPTH = 0.7;
  for (const { x, z } of all) {
    assert.ok(x - CRATE / 2 > PLINTH_EDGE);
    assert.ok(x + CRATE / 2 < COLUMN_GAP / 2);
    assert.ok(z + CRATE / 2 < DOCK_Z - DOCK_DEPTH || Math.abs(x - SPOT_X[3]) > 1.5);
  }
});
