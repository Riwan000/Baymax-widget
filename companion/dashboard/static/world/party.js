// The celebration of a project that reached a new stage, and the handful of
// confetti for a task that is done.
import * as THREE from "./three.module.js";
import { gloss } from "./gloss.js";
import { FACING } from "./layout.js";
import { kitShape, loadKit } from "./kit.js";
import { solidMaterial } from "./parts.js";
import { CLIMB, createConfetti, createFireworks, createSmoke, createStreamers } from "./particles.js";

export const PARTY_SECONDS = 12;
const PUFF_SECONDS = 4;
// More at once would be neither pretty nor cheap. The others wait their turn.
const MOST_PARTIES = 3;
const MOST_PUFFS = 6;
const UP = new THREE.Vector3(0, 1, 0);
const NIGHT = 0.42;

// On the project's own plot, whose front is +z. In the gaps between the robots.
const CANNONS = [{ x: -2.22, turn: 0.4 }, { x: 2.22, turn: -0.4 }];
const CANNON_Z = 5;
const SHOTS = [0.15, 3.6, 7.6];
// In front of the row of robots, clear of the aisle they walk along.
const PODIUM = { z: 5.05, rise: 0.7, foot: 0.66, size: 1.15 };
const BALLOONS = [[-2.4, 0.2], [-1.5, 1.1], [-0.6, 0.5], [0.5, 0.9], [1.4, 0.1], [2.5, 0.7], [-3, 1.4], [3.1, 1.6]];
const BALLOON_COLORS = ["#e8274b", "#f5b92e", "#1fbf8a", "#2f7fe6", "#8d4fe0", "#f0802a"];
// The programme: one at a time, each with room to be seen, and three together
// to end on.
const PROGRAMME = [
  [0.3, "peony", "#ff3b4e", "#ffd27a"], [1.3, "chrysanthemum", "#4d9bff", "#ffffff"], [2.2, "ring", "#33e08c", "#ffb03b"],
  [3.1, "willow", "#ffc46b", "#ffc46b"], [4.3, "peony", "#b46bff", "#7fe3ff"], [5.2, "chrysanthemum", "#ff8a2b", "#ffffff"],
  [6.1, "ring", "#ff5fb0", "#fff0a8"], [7.4, "peony", "#4d9bff", "#ff3b4e"], [7.7, "chrysanthemum", "#ff3b4e", "#ffffff"], [8, "willow", "#ffd9a0", "#ffd9a0"],
];
const FLASH = { rise: 9, fade: 2.4, lasts: 0.35 };

const spread = by => (Math.random() - 0.5) * 2 * by;
const ease = t => 1 - (1 - Math.min(1, Math.max(0, t))) ** 3;

// `onBegin` gets each project as its party starts, which can be after others.
export function createParty(scene, onChange, onBegin = () => {}) {
  let parties = [];
  let waiting = [];
  let puffs = [];
  let day = 1;
  const glow = { power: 0, color: new THREE.Color("#ffffff") };

  const onPlot = (place, x, y, z) => new THREE.Vector3(x, y, z).applyAxisAngle(UP, FACING).add(place);
  const muzzle = (place, { x }) => onPlot(place, x, 1.05, CANNON_Z);
  const aim = ({ turn }) => new THREE.Vector3(turn * 0.8, 1, -0.16).applyAxisAngle(UP, FACING);

  function rockets(place, height) {
    return PROGRAMME.map(([at, kind, color, second], i) => {
      const side = (i % 2 ? 1 : -1) * (0.6 + Math.random() * 3.2);
      return {
        // Well behind the building: over it, they'd be above the picture up close,
        // and behind the names from further away.
        from: onPlot(place, side * 0.8, 0.6, -5), to: onPlot(place, side * 1.4, height + 2 + Math.random() * 3.5, -9 + spread(2)),
        at, kind, color, second,
      };
    });
  }

  function smokeOf(place, bursts) {
    const some = (count, make) => Array.from({ length: count }, make);
    return [
      ...bursts.flatMap(({ to, at, color }) => some(4, () => ({
        from: to, drift: new THREE.Vector3(spread(2.2), spread(2), spread(2.2)), at: at + CLIMB, life: 2.6 + Math.random(), size: 4.2, color,
      }))),
      ...CANNONS.flatMap(cannon => SHOTS.flatMap(at => some(3, (_, i) => ({
        from: muzzle(place, cannon), drift: aim(cannon).multiplyScalar(0.5 + i * 0.6).add(new THREE.Vector3(spread(0.3), 0, spread(0.3))),
        at: at + i * 0.03, life: 1.3 + Math.random() * 0.5, size: 1.5, color: "#ffd9a0",
      })))),
    ];
  }

  function balloonsOf() {
    const balloons = new THREE.InstancedMesh(kitShape("party", "balloon"), gloss().rubber, BALLOONS.length);
    balloons.frustumCulled = false;
    BALLOONS.forEach((_, i) => balloons.setColorAt(i, new THREE.Color(BALLOON_COLORS[i % BALLOON_COLORS.length])));
    return balloons;
  }

  function cannonOf({ x, turn }) {
    const cannon = new THREE.Group();
    const barrel = new THREE.Group();
    barrel.add(new THREE.Mesh(kitShape("party", "cannon"), solidMaterial), new THREE.Mesh(kitShape("party", "brass"), gloss().metal));
    barrel.position.y = 0.1;
    barrel.rotation.set(-0.16, 0, turn * -0.8);
    cannon.add(barrel, new THREE.Mesh(kitShape("party", "stand"), solidMaterial));
    cannon.position.set(x, 0, CANNON_Z);
    return { cannon, barrel };
  }

  // The pieces made in Blender. Without them it is just fireworks and confetti.
  function furnish(group) {
    if (!kitShape("party", "trophy")) return { cannons: [] };
    const podium = new THREE.Group();
    const trophy = new THREE.Mesh(kitShape("party", "trophy"), gloss().metal);
    trophy.position.y = PODIUM.foot;
    podium.add(new THREE.Mesh(kitShape("party", "podium"), solidMaterial), trophy);
    podium.position.z = PODIUM.z;
    podium.scale.setScalar(PODIUM.size);
    const cannons = CANNONS.map(cannonOf);
    const balloons = balloonsOf();
    group.add(podium, balloons, ...cannons.map(({ cannon }) => cannon));
    return { podium, trophy, cannons, balloons };
  }

  function begin({ project, place, height, calm }) {
    const { id } = project;
    const group = new THREE.Group();
    group.position.copy(place);
    group.rotation.y = FACING;
    const bursts = rockets(place, height);
    const shots = CANNONS.flatMap(cannon => SHOTS.map(at => ({
      from: muzzle(place, cannon), toward: aim(cannon), count: 110, streamers: 7, speed: 13, loose: 0.24, at,
    })));
    const show = { id, group, bursts, clock: 0, calm, ...furnish(group) };
    show.particles = calm ? [] : [
      createSmoke(smokeOf(place, bursts)), createFireworks(bursts), createConfetti(shots, PARTY_SECONDS), createStreamers(shots, PARTY_SECONDS),
    ];
    scene.add(group, ...show.particles);
    // Nothing in it moves, so nothing is drawn, and no frame would end it.
    if (calm) {
      show.timer = setTimeout(() => {
        show.clock = PARTY_SECONDS;
        onChange();
      }, PARTY_SECONDS * 1000);
    }
    parties = [...parties, show];
    onBegin(project);
  }

  function end({ group, particles, balloons, timer }) {
    clearTimeout(timer);
    if (group) scene.remove(group);
    scene.remove(...particles);
    // The shapes in the group are everyone's. Only these were made for it.
    balloons?.dispose();
    for (const { geometry, material } of particles) {
      geometry.dispose();
      material.dispose();
    }
  }

  function tick(particles, clock) {
    for (const { material: { uniforms } } of particles) {
      uniforms.time.value = clock;
      uniforms.day.value = day;
    }
  }

  const matrix = new THREE.Matrix4();
  const spot = new THREE.Vector3();
  const lean = new THREE.Quaternion();
  const size = new THREE.Vector3();
  const tip = new THREE.Euler();
  const tint = new THREE.Color();

  function moveParty(show) {
    const { clock, calm, podium, trophy, cannons, balloons } = show;
    const closing = calm ? 1 : ease((PARTY_SECONDS - clock) / 0.7);
    if (podium) {
      // Up out of the ground, and back down into it.
      const up = calm ? 1 : Math.min(ease((clock - 0.2) / PODIUM.rise), closing);
      podium.position.y = -2.6 * (1 - up);
      podium.visible = up > 0.001;
      trophy.rotation.y = calm ? 0 : clock * 0.7;
    }
    for (const { cannon, barrel } of cannons) {
      cannon.scale.setScalar(Math.max(0.001, closing * (calm ? 1 : ease(clock / 0.15))));
      // Kicks back at every shot.
      const since = Math.min(...SHOTS.map(at => (clock >= at ? clock - at : Infinity)));
      barrel.position.y = 0.1 - (calm || since > 1 ? 0 : 0.16 * Math.exp(-since * 9));
    }
    if (balloons) {
      balloons.visible = !calm;
      BALLOONS.forEach(([x, late], i) => {
        const t = Math.max(0, clock - late);
        spot.set(x + Math.sin(t * 1.1 + i) * 0.35, 0.8 + t * 1.25, -1.9 + Math.cos(t * 0.9 + i * 2) * 0.35);
        lean.setFromEuler(tip.set(Math.sin(t * 1.3 + i) * 0.1, i, Math.cos(t * 1.1 + i) * 0.1));
        balloons.setMatrixAt(i, matrix.compose(spot, lean, size.setScalar(Math.max(0.001, 1.15 * ease(t / 0.5) * closing))));
      });
      balloons.instanceMatrix.needsUpdate = true;
    }
    tick(show.particles, clock);
  }

  // The light the bursts throw on the island. It follows a single party, and
  // swells and fades: flashes of the whole picture, from three at once, could
  // set off a seizure.
  function shine(dt) {
    const show = parties.find(({ calm }) => !calm);
    const lit = show?.bursts.findLast(({ at }) => show.clock >= at + CLIMB && show.clock < at + CLIMB + FLASH.lasts);
    if (lit) glow.color.lerp(tint.set(lit.color), 1 - Math.exp(-FLASH.rise * dt));
    glow.power += (Number(Boolean(lit)) - glow.power) * (1 - Math.exp(-(lit ? FLASH.rise : FLASH.fade) * dt));
    if (!show && glow.power < 0.01) glow.power = 0;
  }

  // A project that gets two stages further at once has one party after another.
  const nextUp = () => (parties.length < MOST_PARTIES
    ? waiting.find(({ project }) => !parties.some(({ id }) => id === project.id))
    : undefined);
  const isMoving = () => Boolean(nextUp()) || puffs.length > 0 || parties.some(({ calm }) => !calm);

  // Returns true while something is moving.
  function animate(dt) {
    for (let next = nextUp(); next; next = nextUp()) {
      const started = next;
      waiting = waiting.filter(party => party !== started);
      begin(started);
    }
    for (const show of parties) {
      show.clock += dt;
      if (show.clock < PARTY_SECONDS) moveParty(show);
      else end(show);
    }
    parties = parties.filter(show => show.clock < PARTY_SECONDS);
    for (const puff of puffs) {
      puff.clock += dt;
      tick([puff.mesh], puff.clock);
      if (puff.clock >= PUFF_SECONDS) end({ particles: [puff.mesh] });
    }
    puffs = puffs.filter(puff => puff.clock < PUFF_SECONDS);
    shine(dt);
    return isMoving() || glow.power > 0;
  }

  return {
    animate,
    glow: () => glow,
    // Paper and gold are only as bright as what shines on them.
    setDay(isDay) {
      day = isDay ? 1 : NIGHT;
      for (const material of Object.values(gloss())) material.color.setScalar(isDay ? 1 : 0.6);
    },
    // A project, its plot, its height, and whether to leave out all that moves.
    // It starts when the pieces are here, or have failed to come.
    async celebrate(party) {
      await loadKit("party");
      waiting = [...waiting.filter(({ project }) => project.id !== party.project.id), party];
      onChange();
    },
    puff(at) {
      if (puffs.length >= MOST_PUFFS) return;
      const mesh = createConfetti([{ from: at.clone().setY(1.7), toward: UP, count: 46, speed: 7, loose: 0.5, at: 0 }], PUFF_SECONDS);
      scene.add(mesh);
      puffs = [...puffs, { mesh, clock: 0 }];
      onChange();
    },
    // Whose robots dance, and whether anything needs drawing for it.
    guests: () => new Set(parties.map(({ id }) => id)),
    isOn: isMoving,
  };
}
