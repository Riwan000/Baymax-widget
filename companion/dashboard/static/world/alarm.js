// The alarm light on whatever needs the user's approval: a rotating beacon made
// in Blender (tools/world3d/build_signals.py), which blinks and sweeps its beams
// round. It replaces a pulsing dot that went unnoticed among the other dots.
import * as THREE from "./three.module.js";
import { FACING } from "./layout.js";
import { hasKit, kitShape, loadKit } from "./kit.js";
import { canvasTexture, mergeShapes, solidMaterial } from "./parts.js";

const RED = "#ff2a1f";
// It grows as the camera goes away: from the overview a real one would be a dot
// again.
const SIZE = { near: 1.05, far: 2, from: 24, to: 60 };
// How far below the beacon's place its foot stands.
const FOOT = 0.12;
const LAMP = 0.42;
const TURNS_PER_SECOND = 0.55;
// Well below the three flashes a second that can set off a seizure.
export const BLINKS_PER_SECOND = 1.1;
const BEAM = { length: 3.6, radius: 0.95, strength: 0.85 };
const HALO = { size: 1.7, grow: 1.1 };
const WASH = { radius: 5.6, y: 0.07, strength: 0.6 };
const DARKEST = 0.12;
const STEADY = 0.8;

// From dark to bright and back with soft edges, so that it still reads as a
// blink at the 5 frames a second of a window in the background.
export function blink(time, calm) {
  if (calm) return STEADY;
  const wave = 0.5 + 0.5 * Math.sin(time * BLINKS_PER_SECOND * Math.PI * 2);
  return DARKEST + (1 - DARKEST) * THREE.MathUtils.smoothstep(wave, 0.25, 0.75);
}

// Drawn over what is behind it, not added to it: added light vanishes on grass
// in full sun.
function beamMaterial() {
  return new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, toneMapped: false,
    uniforms: { color: { value: new THREE.Color(RED) }, strength: { value: 0 } },
    vertexShader: `
      varying float vFar;
      varying float vFacing;
      void main() {
        vFar = 1.0 - uv.y;
        vec4 seen = modelViewMatrix * vec4(position, 1.0);
        vFacing = abs(dot(normalize(normalMatrix * normal), normalize(seen.xyz)));
        gl_Position = projectionMatrix * seen;
      }`,
    fragmentShader: `
      uniform vec3 color;
      uniform float strength;
      varying float vFar;
      varying float vFacing;
      void main() {
        gl_FragColor = vec4(color, strength * pow(1.0 - vFar, 1.4) * pow(vFacing, 1.6));
        #include <colorspace_fragment>
      }`,
  });
}

const roundGlow = stops => canvasTexture(128, 128, (ctx, w) => {
  const fade = ctx.createRadialGradient(w / 2, w / 2, 0, w / 2, w / 2, w / 2);
  for (const [at, alpha] of stops) fade.addColorStop(at, `rgba(255,255,255,${alpha})`);
  ctx.fillStyle = fade;
  ctx.fillRect(0, 0, w, w);
});

let look = null;
function makeLook() {
  const lit = { color: RED, transparent: true, depthWrite: false, toneMapped: false };
  // The way of the mirrors, and out from the lamp.
  const beam = turn => new THREE.ConeGeometry(BEAM.radius, BEAM.length, 20, 1, true)
    .translate(0, -BEAM.length / 2, 0).rotateX(-Math.PI / 2).rotateY(turn);
  return {
    beams: [beam(0), beam(Math.PI)],
    beam: beamMaterial(),
    lens: new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.18, transparent: true, opacity: 0.72, emissive: RED, toneMapped: false }),
    halo: new THREE.SpriteMaterial({ ...lit, map: roundGlow([[0, 1], [0.2, 0.62], [0.5, 0.2], [1, 0]]) }),
    wash: new THREE.MeshBasicMaterial({
      // Strongest round the building, which covers the middle.
      ...lit, map: roundGlow([[0, 0.9], [0.55, 0.85], [0.8, 0.35], [1, 0]]), polygonOffset: true, polygonOffsetFactor: -2,
    }),
    ground: new THREE.CircleGeometry(WASH.radius, 32).rotateX(-Math.PI / 2),
    // Whoever needs approval must be seen even when the file can't be loaded.
    plain: new THREE.SphereGeometry(0.28, 16, 10).translate(0, LAMP, 0),
    plainLens: new THREE.MeshBasicMaterial({ color: RED, toneMapped: false }),
    shapes: null,
  };
}

function shapesOf() {
  if (!look.shapes && hasKit("alarm")) {
    const [base, fine, lens, mirror] = ["base", "base-fine", "lens", "mirror"].map(name => kitShape("alarm", name));
    look.shapes = { base: mergeShapes([{ geometry: base }, { geometry: fine }]), lens, mirror };
  }
  return look.shapes;
}

function build() {
  const group = new THREE.Group();
  const lamp = new THREE.Group();
  const spinner = new THREE.Group();
  const shapes = shapesOf();
  if (shapes) {
    lamp.add(new THREE.Mesh(shapes.base, solidMaterial), new THREE.Mesh(shapes.lens, look.lens));
    spinner.add(new THREE.Mesh(shapes.mirror, solidMaterial));
  } else {
    lamp.add(new THREE.Mesh(look.plain, look.plainLens));
  }
  for (const geometry of look.beams) {
    const beam = new THREE.Mesh(geometry, look.beam);
    beam.position.y = LAMP;
    spinner.add(beam);
  }
  const halo = new THREE.Sprite(look.halo);
  halo.position.y = LAMP;
  lamp.add(spinner, halo);
  const wash = new THREE.Mesh(look.ground, look.wash);
  group.add(lamp, wash);
  return { group, lamp, spinner, halo, wash, isPlain: !shapes };
}

export function createAlarms(scene, onChange) {
  look ??= makeLook();
  const alarms = new Map();

  function remove(id) {
    // All they are made of is shared, so nothing is freed.
    scene.remove(alarms.get(id).group);
    alarms.delete(id);
  }

  // `places` maps an id to { x, y, z } of the light and { x, z } of the middle
  // of the ground it lights up.
  function sync(places) {
    if (places.size) loadKit("alarm", onChange);
    for (const [id, alarm] of [...alarms]) if (!places.has(id) || (alarm.isPlain && hasKit("alarm"))) remove(id);
    for (const [id, { light, ground }] of places) {
      if (!alarms.has(id)) {
        alarms.set(id, build());
        scene.add(alarms.get(id).group);
      }
      const { lamp, wash } = alarms.get(id);
      lamp.position.set(light.x, light.y - FOOT, light.z);
      wash.position.set(ground.x, WASH.y, ground.z);
    }
  }

  // They all blink together: one signal, not a row of fairy lights.
  function animate(time, calm, distance) {
    if (!alarms.size) return;
    const size = THREE.MathUtils.mapLinear(THREE.MathUtils.clamp(distance, SIZE.from, SIZE.to), SIZE.from, SIZE.to, SIZE.near, SIZE.far);
    const bright = blink(time, calm);
    look.lens.emissiveIntensity = bright * 0.9;
    look.beam.uniforms.strength.value = BEAM.strength * (0.45 + 0.55 * bright);
    look.halo.opacity = bright;
    look.wash.opacity = bright * WASH.strength;
    look.plainLens.color.set(RED).multiplyScalar(0.35 + 0.65 * bright);
    for (const { lamp, spinner, halo } of alarms.values()) {
      lamp.scale.setScalar(size);
      spinner.rotation.y = FACING + (calm ? 0 : time * TURNS_PER_SECOND * Math.PI * 2);
      halo.scale.setScalar(HALO.size + HALO.grow * bright);
    }
  }

  return { sync, animate, count: () => alarms.size };
}
