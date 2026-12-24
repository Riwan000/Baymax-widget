// What the land is made of. Everything here is worked out per pixel instead of
// being stored in textures, which would cost graphics memory the user's own
// projects need.
import * as THREE from "./three.module.js";
import { COLUMN_GAP, FACING, ROW_GAP } from "./layout.js";

// Between the front of one row of yards and the backs of the next.
const STREET_Z = 7;
const STREET = 0.85;
const LANE = 0.4;
// Paths stop this far inside the flat land.
const PATH_END = 2.2;

const glsl = value => value.toFixed(4);
const toNearest = (value, gap) => Math.abs(((value % gap) + gap * 1.5) % gap - gap / 2);

// How far a point is from the middle of the nearest path, less half its width:
// negative on a path. The shader below works it out the same way.
export function pathDistance(x, z) {
  const right = x * Math.cos(FACING) - z * Math.sin(FACING);
  const front = x * Math.sin(FACING) + z * Math.cos(FACING);
  return Math.min(
    toNearest(front - STREET_Z, ROW_GAP) - STREET,
    toNearest(right - COLUMN_GAP / 2, COLUMN_GAP) - LANE,
  );
}

const NOISE = `
  varying vec3 vGround;
  varying float vUp;
  float hash2(vec2 p) { p = fract(p * vec2(0.1031, 0.1137)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x * 7.13); }
  float hash3(vec3 p) { p = fract(p * vec3(0.1031, 0.1137, 0.0973)); p += dot(p, p.yzx + 33.33); return fract((p.x + p.y) * p.z); }
  float noise2(vec2 p) {
    vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash2(i), hash2(i + vec2(1, 0)), f.x), mix(hash2(i + vec2(0, 1)), hash2(i + vec2(1, 1)), f.x), f.y);
  }
  float noise3(vec3 p) {
    vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
    vec2 e = vec2(1, 0);
    return mix(
      mix(mix(hash3(i), hash3(i + e.xyy), f.x), mix(hash3(i + e.yxy), hash3(i + e.xxy), f.x), f.y),
      mix(mix(hash3(i + e.yyx), hash3(i + e.xyx), f.x), mix(hash3(i + e.yxx), hash3(i + e.xxx), f.x), f.y), f.z);
  }`;

// `surface` may change diffuseColor and sets `bump`, a height in world units.
// `fine` is 1 up close and 0 far away, where small detail would only shimmer.
function material(name, surface, look, uniforms = {}) {
  const made = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 1, ...look });
  made.onBeforeCompile = shader => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec3 vGround;\nvarying float vUp;")
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        vGround = (modelMatrix * vec4(position, 1.0)).xyz;
        vUp = normalize(mat3(modelMatrix) * normal).y;`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${NOISE}\nuniform float landRadius;`)
      .replace("#include <color_fragment>", `#include <color_fragment>
        float bump = 0.0;
        float fine = clamp(1.5 - length(vViewPosition) / 70.0, 0.0, 1.0);
        ${surface}`)
      // Tilts the light by the slope of `bump`, as Three.js does for bump maps.
      .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>
        vec3 alongX = dFdx(-vViewPosition), alongY = dFdy(-vViewPosition);
        vec3 r1 = cross(alongY, normal), r2 = cross(normal, alongX);
        float det = dot(alongX, r1);
        normal = normalize(abs(det) * normal - sign(det) * (dFdx(bump) * r1 + dFdy(bump) * r2));`);
  };
  made.customProgramCacheKey = () => `ground-${name}`;
  return made;
}

// Grass with worn paths. The paths are part of it, not strips laid on top:
// those had ruler-straight edges and cut-off ends.
export function turfMaterial(landRadius) {
  return material("turf", `
    vec2 at = vGround.xz;
    float broad = noise2(at * 0.11) * 0.65 + noise2(at * 0.31 + 7.0) * 0.35;
    float mid = noise2(at * 1.3);
    float blades = noise2(at * vec2(6.0, 9.0));
    float speck = noise2(at * 19.0);
    vec3 lawn = diffuseColor.rgb;
    lawn = mix(lawn * vec3(0.72, 0.82, 0.8), lawn * vec3(1.28, 1.1, 0.95), smoothstep(0.25, 0.75, broad));
    lawn *= 0.8 + 0.4 * mid;
    lawn *= 1.0 + (blades - 0.5) * 0.55 * (0.35 + 0.65 * fine) + (speck - 0.5) * 0.45 * fine;
    vec2 city = vec2(at.x * ${glsl(Math.cos(FACING))} - at.y * ${glsl(Math.sin(FACING))}, at.x * ${glsl(Math.sin(FACING))} + at.y * ${glsl(Math.cos(FACING))});
    float street = abs(mod(city.y - ${glsl(STREET_Z - ROW_GAP / 2)}, ${glsl(ROW_GAP)}) - ${glsl(ROW_GAP / 2)}) - ${glsl(STREET)};
    float lane = abs(mod(city.x, ${glsl(COLUMN_GAP)}) - ${glsl(COLUMN_GAP / 2)}) - ${glsl(LANE)};
    float away = min(street, lane) + (mid - 0.5) * 0.7 + (noise2(at * 3.1) - 0.5) * 0.3 + (blades - 0.5) * 0.1 * fine;
    away = max(away, (length(at) - landRadius + ${glsl(PATH_END)}) * 0.6 + (broad - 0.5) * 2.0);
    float level = smoothstep(-0.05, -0.01, vGround.y) * smoothstep(0.5, 0.8, vUp);
    float path = smoothstep(0.22, -0.28, away) * level;
    float bare = smoothstep(0.74, 0.86, noise2(at * 0.37 + 31.0) + (mid - 0.5) * 0.25) * 0.55 * level;
    vec3 dirt = mix(vec3(0.17, 0.115, 0.06), vec3(0.31, 0.225, 0.125), mid * 0.6 + broad * 0.4);
    dirt *= 0.86 + 0.28 * blades;
    dirt = mix(dirt, vec3(0.42, 0.37, 0.3), smoothstep(0.8, 0.9, speck) * 0.6 * fine);
    diffuseColor.rgb = mix(lawn, dirt, max(path, bare));
    bump = ((blades * 0.05 + speck * 0.02) * fine + mid * 0.07) * (1.0 - path * 0.6) - path * 0.07;`,
  {}, { landRadius });
}

// Layers and cracks on the cliffs, plain grain on whatever faces up.
export function stoneMaterial() {
  return material("stone", `
    float side = 1.0 - smoothstep(0.45, 0.85, vUp);
    float bend = noise3(vGround * 0.16);
    float layers = noise3(vec3(vGround.x * 0.22, vGround.y * 1.5 + bend * 4.0, vGround.z * 0.22));
    float lumps = noise3(vGround * vec3(0.8, 0.5, 0.8) + 11.0);
    float cracks = 1.0 - abs(noise3(vGround * vec3(0.62, 0.17, 0.62) + lumps * 0.35) * 2.0 - 1.0);
    cracks = smoothstep(0.72, 1.0, cracks) * side * smoothstep(0.35, 0.7, bend);
    float grit = noise3(vGround * 4.6);
    diffuseColor.rgb *= 1.0 + ((layers - 0.5) * 0.6 * side + (lumps - 0.5) * 0.35 + (grit - 0.5) * 0.4 * (0.3 + 0.7 * fine));
    diffuseColor.rgb *= 1.0 - cracks * 0.38;
    bump = (layers * 0.35 * side + lumps * 0.45) + grit * 0.09 * fine - cracks * 0.12;`,
  { roughness: 0.95 });
}

// Bushes and stones on the shore: their shape is in the file, this is grain.
export function scrubMaterial() {
  return material("scrub", `
    diffuseColor.rgb *= 1.0 + (noise3(vGround * 5.5) - 0.5) * 0.4;`);
}

// Rings of worn stones, for the plaza. Lies in the xz plane around the middle.
export function pavingMaterial() {
  return material("paving", `
    float out_ = length(vGround.xz) / 0.62;
    float ring = floor(out_);
    float stones = max(1.0, floor(6.2832 * (ring + 0.5) * 0.72));
    float turn = (atan(vGround.z, vGround.x) / 6.2832 + 0.5) * stones + hash2(vec2(ring, 3.0));
    float id = mod(floor(turn), stones);
    vec2 inside = abs(vec2(fract(out_), fract(turn)) - 0.5);
    float edge = max(inside.x, inside.y) + (noise2(vGround.xz * 5.0) - 0.5) * 0.06;
    float joint = smoothstep(0.42, 0.48, edge);
    float worn = noise2(vGround.xz * 9.0);
    diffuseColor.rgb *= 0.74 + 0.36 * hash2(vec2(ring, id) + 5.0) + (worn - 0.5) * 0.25 * fine;
    diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.1, 0.13, 0.05), joint * 0.8);
    bump = (worn * 0.02 - joint * 0.05) * fine;`,
  { vertexColors: false, color: 0xa49b88, roughness: 0.95 });
}
