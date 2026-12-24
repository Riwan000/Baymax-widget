// What the light is like at a time of day. No Three.js and no DOM, so it runs
// under Node's test runner.

// The PC's clock is followed, but not its location: asking for that, or looking
// it up, would tell someone where the user is just to move a sunset.
export const SUNRISE = 6;
export const SUNSET = 18.5;
const DAY = 24;
// How high the sun and the moon climb. Straight overhead leaves no shadows.
const TOP_HEIGHT = { sun: 1.05, moon: 0.85 };

export const hoursOf = date => date.getHours() + date.getMinutes() / 60 + date.getSeconds() / 3600;

// Colours are sRGB [r, g, b] from 0 to 1. `height` is how far the sun is above
// (or below) the horizon, from -1 to 1.
const MOODS = [
  { height: -1, top: [0.012, 0.027, 0.075], horizon: [0.045, 0.09, 0.17], below: [0.02, 0.045, 0.1], cloud: [0.13, 0.17, 0.27], light: [0.78, 0.85, 1], power: 0.9, sky: [0.56, 0.63, 0.78], ground: [0.2, 0.22, 0.26], fill: 1.15, stars: 1 },
  { height: -0.22, top: [0.025, 0.05, 0.13], horizon: [0.13, 0.15, 0.28], below: [0.05, 0.08, 0.17], cloud: [0.2, 0.22, 0.34], light: [0.78, 0.84, 1], power: 0.65, sky: [0.6, 0.62, 0.77], ground: [0.22, 0.22, 0.26], fill: 1.2, stars: 0.8 },
  { height: -0.02, top: [0.13, 0.2, 0.4], horizon: [0.95, 0.5, 0.33], below: [0.42, 0.33, 0.45], cloud: [0.86, 0.56, 0.52], light: [1, 0.66, 0.46], power: 0.9, sky: [0.82, 0.74, 0.78], ground: [0.36, 0.3, 0.28], fill: 1.5, stars: 0.15 },
  { height: 0.16, top: [0.24, 0.44, 0.7], horizon: [1, 0.76, 0.52], below: [0.62, 0.62, 0.7], cloud: [1, 0.84, 0.74], light: [1, 0.74, 0.48], power: 2.3, sky: [0.75, 0.76, 0.85], ground: [0.32, 0.27, 0.2], fill: 1.3, stars: 0 },
  { height: 0.5, top: [0.2, 0.47, 0.8], horizon: [0.72, 0.86, 0.95], below: [0.5, 0.7, 0.86], cloud: [1, 0.99, 0.97], light: [1, 0.94, 0.82], power: 3, sky: [0.72, 0.86, 1], ground: [0.33, 0.34, 0.22], fill: 1.5, stars: 0 },
  { height: 1, top: [0.17, 0.44, 0.8], horizon: [0.7, 0.86, 0.96], below: [0.47, 0.69, 0.87], cloud: [1, 1, 1], light: [1, 0.96, 0.88], power: 3.2, sky: [0.74, 0.88, 1], ground: [0.34, 0.36, 0.24], fill: 1.5, stars: 0 },
];

const blend = (a, b, t) => (Array.isArray(a) ? a.map((v, i) => v + (b[i] - v) * t) : a + (b - a) * t);

// A direction for something `along` (0 rising, 1 setting) its way across.
function across(along, top) {
  const height = Math.sin(along * Math.PI) * top;
  const turn = (along - 0.5) * Math.PI * 0.9;
  // Culminates behind the camera's right shoulder: from the far side, every
  // building would show the viewer its dark face at noon.
  const heading = 0.55 + 0.5 + turn;
  return [Math.sin(heading) * Math.cos(height), Math.sin(height), Math.cos(heading) * Math.cos(height)];
}

export function daylight(hours) {
  const length = SUNSET - SUNRISE;
  const isDay = hours >= SUNRISE && hours < SUNSET;
  const along = isDay ? (hours - SUNRISE) / length : ((hours - SUNSET + DAY) % DAY) / (DAY - length);
  const height = Math.sin(along * Math.PI) * (isDay ? 1 : -1);
  const above = MOODS.findIndex(mood => mood.height >= height);
  const to = MOODS[Math.max(above, 1)];
  const from = MOODS[Math.max(above, 1) - 1];
  const t = (height - from.height) / (to.height - from.height);
  const { height: _, ...mood } = Object.fromEntries(Object.keys(to).map(key => [key, blend(from[key], to[key], t)]));
  const direction = across(along, isDay ? TOP_HEIGHT.sun : TOP_HEIGHT.moon);
  return { ...mood, isDay, height, direction };
}
