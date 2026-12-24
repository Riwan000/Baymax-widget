// The sky around the island: its colours, the sun or moon, stars and clouds.
import * as THREE from "./three.module.js";
import { daylight } from "./daylight.js";

const CLOUDS = 26;
const FAR_CLOUDS = 16;
const PUFFS = 7;
const PUFF_PIXELS = 128;
const DRIFT = 0.004;
// Where the tops of the near clouds may reach: under the island's edge. The
// camera is always above the ground, so a cloud down here can never come between
// it and a building or a red beacon.
const HIGHEST = -0.05;
// From a cloud's middle to its highest possible wisp, in cloud sizes.
const CLOUD_TOP = 1.25;
const FAR = 900;

// Seeded, so the sky is the same one after a reload.
function randomFrom(seed) {
  let state = seed;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function createDome() {
  const uniforms = {
    top: { value: new THREE.Color() }, horizon: { value: new THREE.Color() }, below: { value: new THREE.Color() },
    light: { value: new THREE.Color() }, toward: { value: new THREE.Vector3(0, 1, 0) },
    stars: { value: 0 }, moon: { value: 0 },
  };
  const dome = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 24), new THREE.ShaderMaterial({
    uniforms, side: THREE.BackSide, depthWrite: false, depthTest: false,
    vertexShader: `
      varying vec3 way;
      void main() {
        way = position;
        gl_Position = projectionMatrix * vec4(mat3(viewMatrix) * position * 10.0, 1.0);
      }`,
    fragmentShader: `
      varying vec3 way;
      uniform vec3 top, horizon, below, light, toward;
      uniform float stars, moon;
      float hash(vec3 p) { return fract(sin(dot(p, vec3(127.1, 311.7, 74.7))) * 43758.5453); }
      void main() {
        vec3 d = normalize(way);
        vec3 color = d.y > 0.0 ? mix(horizon, top, pow(min(d.y * 1.6, 1.0), 0.6)) : mix(horizon, below, pow(min(-d.y * 2.2, 1.0), 0.55));
        float near = max(dot(d, toward), 0.0);
        color += light * (pow(near, 6.0) * 0.12 + pow(near, 90.0) * 0.3) * (1.0 - moon * 0.75);
        float disc = smoothstep(0.99930, 0.99955, near);
        color = mix(color, moon > 0.5 ? vec3(0.86, 0.9, 1.0) : light * 1.25, disc);
        if (stars > 0.0) {
          vec3 cell = d * 170.0;
          float seed = hash(floor(cell));
          float point = smoothstep(0.32, 0.0, length(fract(cell) - 0.5));
          color += vec3(0.85, 0.9, 1.0) * point * step(0.9965, seed) * stars * (0.4 + 0.6 * fract(seed * 9137.0));
        }
        gl_FragColor = vec4(color, 1.0);
        #include <colorspace_fragment>
      }`,
  }));
  dome.frustumCulled = false;
  dome.renderOrder = -10;
  return { dome, uniforms };
}

// A soft lump. Drawn here instead of loaded: it is one 128 pixel texture.
function puffTexture() {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = PUFF_PIXELS;
  const ctx = canvas.getContext("2d");
  const random = randomFrom(5);
  for (let i = 0; i < 46; i++) {
    const angle = random() * Math.PI * 2;
    const reach = Math.sqrt(random()) * 0.27 * PUFF_PIXELS;
    const size = (0.08 + random() * 0.13) * PUFF_PIXELS;
    const x = PUFF_PIXELS / 2 + Math.cos(angle) * reach;
    const y = PUFF_PIXELS / 2 + Math.sin(angle) * reach;
    const blob = ctx.createRadialGradient(x, y, 0, x, y, size);
    blob.addColorStop(0, "rgba(255,255,255,.34)");
    blob.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = blob;
    ctx.fillRect(0, 0, PUFF_PIXELS, PUFF_PIXELS);
  }
  return new THREE.CanvasTexture(canvas);
}

// Every puff of every cloud is one quad in a single draw call.
function createClouds() {
  const uniforms = {
    map: { value: puffTexture() }, tint: { value: new THREE.Color() }, shade: { value: new THREE.Color() },
    turn: { value: 0 }, span: { value: 1 },
  };
  const random = randomFrom(77);
  const count = (CLOUDS + FAR_CLOUDS) * PUFFS;
  const place = new Float32Array(count * 4);
  const look = new Float32Array(count * 3);
  let at = 0;
  for (let cloud = 0; cloud < CLOUDS + FAR_CLOUDS; cloud++) {
    const isFar = cloud >= CLOUDS;
    const angle = random() * Math.PI * 2;
    // Near ones are measured in island radii, far ones in world units.
    const away = isFar ? FAR * (0.8 + random() * 0.3) : 1.15 + random() * 2.1;
    const size = isFar ? 90 + random() * 80 : 0.26 + random() * 0.3;
    const height = isFar ? (random() - 0.55) * 260 : HIGHEST - size * CLOUD_TOP - random() * 0.9;
    for (let puff = 0; puff < PUFFS; puff++) {
      const side = (puff / (PUFFS - 1) - 0.5) * 2;
      const bulk = 1 - Math.abs(side) * 0.55;
      const lift = (random() - 0.35) * 0.32 * bulk;
      const swing = (side * size * 0.95) / away;
      place.set([angle + swing, away + (random() - 0.5) * size * 0.5, height + lift * size, size * bulk * (0.8 + random() * 0.4)], at * 4);
      look.set([isFar ? 1 : 0, 0.55 + random() * 0.3, random() * Math.PI * 2], at * 3);
      at += 1;
    }
  }
  const quad = new THREE.PlaneGeometry(2, 2);
  const geometry = new THREE.InstancedBufferGeometry();
  geometry.index = quad.index;
  geometry.setAttribute("position", quad.attributes.position);
  geometry.setAttribute("place", new THREE.InstancedBufferAttribute(place, 4));
  geometry.setAttribute("look", new THREE.InstancedBufferAttribute(look, 3));
  geometry.instanceCount = count;
  const clouds = new THREE.Mesh(geometry, new THREE.ShaderMaterial({
    uniforms, transparent: true, depthWrite: false,
    vertexShader: `
      attribute vec4 place;
      attribute vec3 look;
      uniform float turn, span;
      varying vec2 spot;
      varying float strength, lit;
      void main() {
        float scale = mix(span, 1.0, look.x);
        float angle = place.x + turn * mix(1.0, 0.25, look.x);
        vec4 center = viewMatrix * vec4(sin(angle) * place.y * scale, place.z * scale, cos(angle) * place.y * scale, 1.0);
        float c = cos(look.z), s = sin(look.z);
        spot = mat2(c, s, -s, c) * position.xy * 0.5 + 0.5;
        lit = position.y * 0.5 + 0.5;
        // Thins out near the camera, or one cloud could hide the whole rock.
        strength = look.y * mix(smoothstep(1.0, 3.0, -center.z / scale), 1.0, look.x);
        center.xy += position.xy * vec2(1.25, 0.85) * place.w * scale;
        gl_Position = projectionMatrix * center;
      }`,
    fragmentShader: `
      uniform sampler2D map;
      uniform vec3 tint, shade;
      varying vec2 spot;
      varying float strength, lit;
      void main() {
        float cover = texture2D(map, spot).a * strength;
        if (cover < 0.01) discard;
        gl_FragColor = vec4(mix(shade, tint, smoothstep(0.15, 0.75, lit)), cover);
        #include <colorspace_fragment>
      }`,
  }));
  clouds.frustumCulled = false;
  clouds.renderOrder = -5;
  return { clouds, uniforms };
}

const paint = (color, rgb) => color.setRGB(...rgb, THREE.SRGBColorSpace);

export function createSky(scene) {
  const { dome, uniforms: air } = createDome();
  const { clouds, uniforms: mist } = createClouds();
  const fill = new THREE.HemisphereLight();
  // One light plays the sun by day and the moon by night: a second one would
  // double the cost of every shadow.
  const sun = new THREE.DirectionalLight();
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.normalBias = 0.05;
  scene.add(dome, clouds, fill, sun, sun.target);
  let reach = 1;
  let now = daylight(12);

  function aim() {
    sun.position.set(...now.direction).multiplyScalar(reach * 1.8);
    sun.updateMatrixWorld();
  }

  // Returns what the light is now like.
  function setTime(hours) {
    now = daylight(hours);
    paint(air.top.value, now.top);
    paint(air.horizon.value, now.horizon);
    paint(air.below.value, now.below);
    paint(air.light.value, now.light);
    air.toward.value.set(...now.direction);
    air.stars.value = now.stars;
    air.moon.value = now.isDay ? 0 : 1;
    paint(mist.tint.value, now.cloud);
    paint(mist.shade.value, now.cloud.map((v, i) => v * 0.55 + now.below[i] * 0.4));
    paint(sun.color, now.light);
    sun.intensity = now.power;
    paint(fill.color, now.sky);
    paint(fill.groundColor, now.ground);
    fill.intensity = now.fill;
    aim();
    return now;
  }

  return {
    setTime,
    drift: dt => { mist.turn.value += dt * DRIFT; },
    // `radius` is the island's: the near clouds and the shadows reach as far.
    fit(radius) {
      reach = radius * 1.35;
      mist.span.value = radius;
      Object.assign(sun.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 1, far: reach * 4 });
      sun.shadow.camera.updateProjectionMatrix();
      aim();
    },
    setEco(on) {
      clouds.visible = !on;
      sun.castShadow = !on;
    },
  };
}
