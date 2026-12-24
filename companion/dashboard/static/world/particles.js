// Fireworks, their smoke, confetti and streamers. Each piece's whole flight is
// worked out on the graphics chip from where and when it started, so however
// many there are, a frame costs the processor a few numbers.
import * as THREE from "./three.module.js";

// Thrown into air that slows it down, and falling.
const FLIGHT = `
  vec3 flight(vec3 start, vec3 speed, float drag, float fall, float t) {
    float gone = (1.0 - exp(-drag * t)) / drag;
    return start + speed * gone - vec3(0.0, fall * (t - gone) / drag, 0.0);
  }`;
const spread = by => (Math.random() - 0.5) * 2 * by;

// `rows` holds one array of numbers per piece for every attribute.
function instanced(shape, rows, material) {
  const geometry = new THREE.InstancedBufferGeometry();
  geometry.setIndex(shape.index);
  geometry.setAttribute("position", shape.attributes.position);
  let count = 0;
  for (const [name, values] of Object.entries(rows)) {
    count = values.length;
    geometry.setAttribute(name, new THREE.InstancedBufferAttribute(new Float32Array(values.flat()), values[0].length));
  }
  geometry.instanceCount = count;
  const mesh = new THREE.Mesh(geometry, material);
  // Its box is that of a single piece at the middle of the world.
  mesh.frustumCulled = false;
  return mesh;
}

// --- Confetti and streamers ---

const COLORS = ["#e8274b", "#f5b92e", "#1fbf8a", "#2f7fe6", "#8d4fe0", "#f0802a", "#f4f1ea"];
const tintOf = i => new THREE.Color(COLORS[i % COLORS.length]).toArray();
// Paper of three cuts: strips, squares and small foil.
const CUTS = [[0.2, 0.08], [0.13, 0.12], [0.09, 0.07]];

// How light falls on paper: from above and a little from the front. Foil throws
// it back as a flash when it happens to turn the right way.
const PAPER_LIGHT = `
  vec3 paper(vec3 tint, vec3 normal_, float foil, float day) {
    float lit = abs(dot(normal_, normalize(vec3(0.35, 0.85, 0.4))));
    return tint * (0.34 + 0.66 * lit) * day + vec3(1.0, 0.95, 0.82) * foil * pow(lit, 24.0) * (0.35 + 0.65 * day);
  }`;
const paperMaterial = (life, vertexShader) => new THREE.ShaderMaterial({
  side: THREE.DoubleSide, toneMapped: false,
  uniforms: { time: { value: 0 }, life: { value: life }, day: { value: 1 } },
  vertexShader,
  fragmentShader: `
    varying vec3 vColor;
    void main() {
      gl_FragColor = vec4(vColor, 1.0);
      #include <colorspace_fragment>
    }`,
});

const CONFETTI = `
  attribute vec3 start;
  attribute vec3 speed;
  attribute vec3 tint;
  attribute vec4 spin;
  // When it starts, its width and height, and how shiny it is.
  attribute vec4 being;
  uniform float time;
  uniform float life;
  uniform float day;
  varying vec3 vColor;
  ${FLIGHT}
  ${PAPER_LIGHT}
  vec3 turned(vec3 v, vec3 axis, float angle) {
    return v * cos(angle) + cross(axis, v) * sin(angle) + axis * dot(axis, v) * (1.0 - cos(angle));
  }
  void main() {
    float t = max(time - being.x, 0.0);
    // Light paper is stopped sooner and falls slower than heavy.
    float light = 0.75 + 0.5 * fract(spin.w * 3.7);
    vec3 at = flight(start, speed, 2.1 * light, 3.6 / light, t);
    // It flutters: slides from side to side as it comes down.
    at.xz += 0.3 * sin(t * (2.0 + light) + spin.w * vec2(1.0, 1.7)) * min(t * 0.7, 1.0);
    float ground = 0.05 + 0.02 * fract(spin.w * 9.1);
    float down = step(at.y, ground);
    at.y = max(at.y, ground);
    vec3 axis = normalize(spin.xyz);
    float angle = spin.w + t * (5.0 + 6.0 * light);
    // Slightly bent, as paper is.
    vec3 flat_ = vec3(position.x * being.y, position.y * being.z, 0.1 * being.y * position.x * position.x * 4.0);
    vec3 bent = normalize(vec3(-position.x * 0.8, 0.0, 1.0));
    float turn = spin.w * 4.0;
    vec3 lying = vec3(flat_.x * cos(turn) - flat_.y * sin(turn), flat_.z, flat_.x * sin(turn) + flat_.y * cos(turn));
    vec3 shape = mix(turned(flat_, axis, angle), lying, down);
    vec3 facing = mix(turned(bent, axis, angle), vec3(0.0, 1.0, 0.0), down);
    float size = step(being.x, time) * (1.0 - smoothstep(life - 1.0, life, time));
    vColor = paper(tint, facing, being.w * (1.0 - down), day);
    gl_Position = projectionMatrix * viewMatrix * vec4(at + shape * size, 1.0);
  }`;

// A ribbon hangs along its own path, a moment behind itself, and curls.
const STREAMER = `
  attribute vec3 start;
  attribute vec3 speed;
  attribute vec3 tint;
  // When it starts, how it is turned, how tightly it curls, how long it is.
  attribute vec4 being;
  uniform float time;
  uniform float life;
  uniform float day;
  varying vec3 vColor;
  ${FLIGHT}
  ${PAPER_LIGHT}
  void main() {
    float along = position.x + 0.5;
    float t = max(time - being.x - along * being.w * 0.12, 0.0);
    vec3 at = flight(start, speed, 1.5, 3.0, t);
    // Tight at first, and it opens as it goes.
    float open = smoothstep(0.0, 1.2, t);
    float turn = being.y + along * being.z + t * 2.2;
    float wide = 0.1 * open * (0.4 + along);
    at += vec3(cos(turn) * wide, along * being.w * 0.55 * open, sin(turn) * wide);
    float down = step(at.y, 0.07);
    at.y = max(at.y, 0.07);
    vec3 out_ = vec3(cos(turn), 0.0, sin(turn));
    float size = step(being.x, time) * (1.0 - smoothstep(life - 1.0, life, time));
    vec3 side = mix(vec3(0.0, 1.0, 0.0), out_, down) * position.y * 0.065 * size;
    vColor = paper(tint, mix(normalize(out_ + vec3(0.0, 0.4, 0.0)), vec3(0.0, 1.0, 0.0), down), 0.25, day);
    gl_Position = projectionMatrix * viewMatrix * vec4(at + side, 1.0);
  }`;

// `sources` are { from, toward, count, streamers, speed, loose, at }: which way
// it is shot, how hard, how far it scatters, and when.
const thrown = ({ toward, speed, loose }) => {
  const power = speed * (0.4 + 0.6 * Math.sqrt(Math.random()));
  return toward.toArray().map(way => (way + spread(loose)) * power);
};
const pieces = (sources, key) => sources.flatMap(source => Array.from({ length: source[key] ?? 0 }, () => source));

export function createConfetti(sources, life) {
  const all = pieces(sources, "count");
  return instanced(new THREE.PlaneGeometry(1, 1, 2, 1), {
    start: all.map(({ from }) => from.toArray()),
    speed: all.map(thrown),
    tint: all.map((_, i) => tintOf(i)),
    spin: all.map(() => [spread(1), spread(1), spread(1) + 0.01, Math.random() * 6.3]),
    being: all.map(({ at }, i) => [at + Math.random() * 0.12, ...CUTS[i % CUTS.length], i % CUTS.length === 2 ? 1.3 : 0.3]),
  }, paperMaterial(life, CONFETTI));
}

export function createStreamers(sources, life) {
  const all = pieces(sources, "streamers");
  return instanced(new THREE.PlaneGeometry(1, 1, 26, 1), {
    start: all.map(({ from }) => from.toArray()),
    speed: all.map(thrown),
    tint: all.map((_, i) => tintOf(i * 3 + 1)),
    being: all.map(({ at }) => [at + Math.random() * 0.08, Math.random() * 6.3, 14 + Math.random() * 10, 1.1 + Math.random() * 0.8]),
  }, paperMaterial(life, STREAMER));
}

// --- Fireworks ---

export const CLIMB = 0.8;
const GOLDEN = 2.39996;
// The kinds of shell. `trail` is how many seconds of its path a spark still
// glows behind it, which is what makes a willow a willow.
export const SHELLS = {
  peony: { sparks: 130, speed: 9, drag: 1.9, fall: 2.4, life: 1.5, trail: 0.13, inner: 0.35 },
  chrysanthemum: { sparks: 150, speed: 9.5, drag: 1.7, fall: 2.2, life: 1.9, trail: 0.34, inner: 0 },
  willow: { sparks: 110, speed: 7.6, drag: 1.5, fall: 2.9, life: 2.9, trail: 0.62, inner: 0, glitter: 1 },
  ring: { sparks: 90, speed: 8.6, drag: 1.8, fall: 2.2, life: 1.5, trail: 0.16, inner: 0.4, flat: true },
};
const CLIMB_SPARKS = 34;

// Every spark is a streak along its own path, as the eye and a camera see it.
// Round dots looked like balls of cotton wool.
function sparkMaterial() {
  return new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, toneMapped: false, premultipliedAlpha: true, side: THREE.DoubleSide,
    uniforms: { time: { value: 0 }, view: { value: new THREE.Vector2(1, 1) }, day: { value: 1 } },
    vertexShader: `
      attribute vec3 start;
      attribute vec3 speed;
      attribute vec3 tint;
      // When it starts, how long it lasts, how long its streak is, its width.
      attribute vec4 being;
      // Drag, fall, and how much it glitters.
      attribute vec3 air;
      uniform float time;
      uniform vec2 view;
      uniform float day;
      varying vec3 vColor;
      varying float vAlpha;
      varying vec2 vAcross;
      ${FLIGHT}
      void main() {
        float t = time - being.x;
        float age = clamp(t / being.y, 0.0, 1.0);
        float back = position.x + 0.5;
        float alive = step(0.0, t) * step(t, being.y);
        vec4 head = viewMatrix * vec4(flight(start, speed, air.x, air.y, max(t, 0.0)), 1.0);
        vec4 tail = viewMatrix * vec4(flight(start, speed, air.x, air.y, max(t - being.z, 0.0)), 1.0);
        vec4 a = projectionMatrix * head;
        vec4 b = projectionMatrix * tail;
        vec2 way = (a.xy / a.w - b.xy / b.w) * view;
        way = length(way) > 0.01 ? normalize(way) : vec2(1.0, 0.0);
        // In pixels, and never so thin that it breaks into dots.
        float wide = clamp(being.w * projectionMatrix[1][1] * view.y / a.w, 2.2 + 1.2 * day, 9.0) * (1.0 - 0.6 * back);
        vec4 at = mix(a, b, back);
        // Half a width beyond the head, or a spark standing still would vanish.
        vec2 off = vec2(-way.y, way.x) * position.y * 2.0 * wide + way * wide * (back < 0.5 ? 1.0 : 0.0);
        at.xy += off / view * at.w;
        gl_Position = alive > 0.0 && a.w > 0.1 ? at : vec4(2.0, 2.0, 2.0, 1.0);
        // White hot, then its own colour, then a dying ember. By day the white
        // would only look like a puff of cotton.
        vec3 hot = mix(vec3(1.0, 0.97, 0.9), tint, max(day * 0.85, smoothstep(0.0, 0.1, age)));
        vColor = mix(hot, tint * vec3(0.75, 0.35, 0.18), smoothstep(0.62, 1.0, age));
        float seed = fract(sin(dot(speed, vec3(12.9, 78.2, 37.7))) * 43758.5);
        float flicker = 0.5 + 0.5 * sin(time * (30.0 + 25.0 * seed) + seed * 40.0);
        float unsteady = max(air.z, smoothstep(0.55, 0.8, age) * 0.8);
        // All of them start on one spot, where together they'd be a white ball.
        vAlpha = (0.25 + 0.75 * smoothstep(0.0, 0.07, age)) * pow(1.0 - age, 0.7 - 0.3 * day) * mix(1.0, flicker, unsteady * smoothstep(0.15, 0.4, age));
        vAcross = vec2(position.y * 2.0, back);
      }`,
    fragmentShader: `
      uniform float day;
      varying vec3 vColor;
      varying float vAlpha;
      varying vec2 vAcross;
      void main() {
        float side = 1.0 - abs(vAcross.x);
        // A bright thread in a faint glow.
        float thread = smoothstep(0.45, 0.95, side);
        float glow = side * side * 0.38;
        float bright = vAlpha * (thread + glow) * pow(1.0 - vAcross.y, 1.3);
        if (bright < 0.008) discard;
        gl_FragColor = vec4(mix(vColor, vec3(1.0), (0.5 - 0.35 * day) * thread * (1.0 - vAcross.y)), 1.0);
        #include <colorspace_fragment>
        // At night it adds light. Against a bright sky added light hardly shows,
        // so by day it covers what is behind it too.
        gl_FragColor = vec4(gl_FragColor.rgb * bright, bright * (0.25 + 0.65 * day));
      }`,
  });
}

// Which way spark `i` of a shell flies: evenly over a ball, or round a ring.
function wayOf(i, count, { flat }, tilt) {
  if (flat) return new THREE.Vector3(Math.cos((i / count) * Math.PI * 2), 0, Math.sin((i / count) * Math.PI * 2)).applyEuler(tilt);
  const y = 1 - (2 * (i + 0.5)) / count;
  const around = Math.sqrt(1 - y * y);
  // Not quite evenly, or it looks like a drawing of a firework.
  return new THREE.Vector3(around * Math.cos(i * GOLDEN) + spread(0.07), y + spread(0.07), around * Math.sin(i * GOLDEN) + spread(0.07));
}

// `bursts` are { from, to, at, kind, color, second }: a shell climbs on a tail of
// sparks and opens.
export function createFireworks(bursts) {
  const rows = { start: [], speed: [], tint: [], being: [], air: [] };
  const spark = (start, speed, tint, being, air) => {
    for (const [name, value] of Object.entries({ start, speed, tint, being, air })) rows[name].push(value);
  };
  const ember = new THREE.Color("#ffb45c").toArray();
  for (const { from, to, at, kind, color, second } of bursts) {
    const shell = SHELLS[kind];
    for (let i = 0; i < CLIMB_SPARKS; i++) {
      const up = i / CLIMB_SPARKS;
      // Slower towards the top, as anything thrown is.
      const point = from.clone().lerp(to, 1 - (1 - up) ** 1.8).toArray();
      spark(point, [spread(0.5), 0.6, spread(0.5)], ember, [at + up * CLIMB, 0.3 + Math.random() * 0.35, 0.12, 0.02], [1, 3, 0.7]);
    }
    const [outer, inner] = [color, second].map(c => new THREE.Color(c).toArray());
    const tilt = new THREE.Euler(spread(0.7), 0, spread(0.7));
    for (let i = 0; i < shell.sparks; i++) {
      const isInner = Math.random() < shell.inner;
      const power = shell.speed * (isInner ? 0.45 : 0.9 + Math.random() * 0.16);
      const way = wayOf(i, shell.sparks, isInner ? {} : shell, tilt).multiplyScalar(power).toArray();
      const life = shell.life * (0.75 + Math.random() * 0.4);
      spark(to.toArray(), way, isInner ? inner : outer, [at + CLIMB, life, shell.trail, 0.045], [shell.drag, shell.fall, shell.glitter ?? 0]);
    }
  }
  const mesh = instanced(new THREE.PlaneGeometry(1, 1), rows, sparkMaterial());
  // Widths are worked out in pixels, so they need the picture's size.
  mesh.onBeforeRender = renderer => renderer.getDrawingBufferSize(mesh.material.uniforms.view.value).multiplyScalar(0.5);
  mesh.renderOrder = 2;
  return mesh;
}

// --- Smoke ---

// `puffs` are { from, drift, at, life, size, color }: `color` is what lights it
// up at first.
export function createSmoke(puffs) {
  const material = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, toneMapped: false,
    uniforms: { time: { value: 0 }, day: { value: 1 } },
    vertexShader: `
      attribute vec3 start;
      attribute vec3 drift;
      attribute vec3 tint;
      // When it starts, how long it lasts, how big it gets, and which way up.
      attribute vec4 being;
      uniform float time;
      uniform float day;
      varying vec2 vAt;
      varying vec3 vColor;
      varying float vAlpha;
      varying float vSeed;
      void main() {
        float t = time - being.x;
        float age = clamp(t / being.y, 0.0, 1.0);
        float alive = step(0.0, t) * step(t, being.y);
        vec4 seen = viewMatrix * vec4(start + drift * (1.0 - exp(-t * 1.4)) + vec3(0.25 * t, 0.05 * t, 0.0), 1.0);
        seen.xy += position.xy * being.z * (0.3 + 0.7 * sqrt(age)) * alive;
        vAt = position.xy * 2.0;
        vSeed = being.w;
        // The burst lights it from inside, and only for a moment.
        vColor = mix(mix(vec3(0.05, 0.055, 0.07), vec3(0.8, 0.82, 0.85), day), tint, 0.65 * exp(-t * 3.5));
        vAlpha = alive * smoothstep(0.0, 0.08, age) * pow(1.0 - age, 1.5) * 0.34;
        gl_Position = projectionMatrix * seen;
      }`,
    fragmentShader: `
      varying vec2 vAt;
      varying vec3 vColor;
      varying float vAlpha;
      varying float vSeed;
      void main() {
        float ragged = 0.16 * sin(vAt.x * 5.0 + vSeed) * sin(vAt.y * 6.0 + vSeed * 2.0) + 0.09 * sin(vAt.x * 11.0 - vAt.y * 9.0 + vSeed * 3.0);
        float thick = smoothstep(1.0, 0.1, length(vAt) + ragged);
        if (thick * vAlpha < 0.004) discard;
        gl_FragColor = vec4(vColor, thick * vAlpha);
        #include <colorspace_fragment>
      }`,
  });
  const mesh = instanced(new THREE.PlaneGeometry(1, 1), {
    start: puffs.map(({ from }) => from.toArray()),
    drift: puffs.map(({ drift }) => drift.toArray()),
    tint: puffs.map(({ color }) => new THREE.Color(color).toArray()),
    being: puffs.map(({ at, life, size }) => [at, life, size, Math.random() * 6.3]),
  }, material);
  mesh.renderOrder = 1;
  return mesh;
}
