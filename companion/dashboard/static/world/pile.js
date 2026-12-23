// How many crates a project's tokens make, and where each one goes. No
// Three.js and no DOM.

// A thousand tokens is the first crate, and every further crate means twice as
// many. One crate per million would leave most projects with none and bury the
// biggest: real totals run from four thousand to fifty million.
const FIRST_CRATE = 1000;
export const MAX_CRATES = 20;
export const CRATE = 0.44;

export function crateCount(tokens) {
  if (!(tokens > 0)) return 0;
  return Math.min(MAX_CRATES, 1 + Math.max(0, Math.floor(Math.log2(tokens / FIRST_CRATE))));
}

// Right of the building, behind the docks: nobody walks there.
const CORNER = { x: 2.42, z: 1.35 };
const GAP = 0.04;
const PITCH = CRATE + GAP;
// Each layer as columns by rows; a layer rests wholly on the one below.
const LAYERS = [{ across: 3, deep: 4 }, { across: 2, deep: 3 }, { across: 1, deep: 2 }];

const SPOTS = LAYERS.flatMap(({ across, deep }, layer) =>
  Array.from({ length: across * deep }, (_, i) => ({
    x: CORNER.x + ((i % across) + layer / 2) * PITCH,
    y: CRATE / 2 + layer * CRATE,
    // From the front backwards, so a small pile is in plain view.
    z: CORNER.z - (Math.floor(i / across) + layer / 2) * PITCH,
  })));

export const crateSpot = index => SPOTS[index];
