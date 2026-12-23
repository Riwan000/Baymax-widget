// Project names over the buildings, as ordinary text elements so they stay
// sharp at any zoom.
import { Vector3 } from "./three.module.js";
import { placeLabels } from "./layout.js";
import { STAGE_NAME, STAGE_NOTE, STATE, TYPE_NAME, formatTokens } from "./palette.js";
import { byLabelPriority, isActive } from "./state.js";

const MAX_NAME = 26;
// Kept free around each label.
const ROOM = { x: 6, y: 2 };
const wholePixels = value => Math.round(value * devicePixelRatio) / devicePixelRatio;
const truncate = name => (name.length > MAX_NAME ? `${name.slice(0, MAX_NAME - 1)}…` : name);

function stageText(stage) {
  if (!stage) return "not in a known project";
  const note = STAGE_NOTE[stage.source];
  return `S${stage.id} ${STAGE_NAME[stage.id]}${note ? ` (${note})` : ""}`;
}

function crewText(crew, hidden) {
  if (crew < 2) return "";
  return hidden ? `${crew} agents (+${hidden} not shown)` : `${crew} agents`;
}

function build(container) {
  const root = document.createElement("div");
  const name = document.createElement("span");
  const chip = document.createElement("span");
  const more = document.createElement("span");
  const detail = document.createElement("div");
  root.className = "label";
  name.className = "name";
  chip.className = "chip";
  more.className = "more";
  detail.className = "detail";
  root.append(name, chip, more, detail);
  container.append(root);
  return { root, name, chip, more, detail, key: "", width: 0, height: 0 };
}

export function createLabels(container) {
  const labels = new Map();
  const point = new Vector3();
  let shown = new Map();

  function write(label, project, full, detailed, hidden) {
    const crew = project.sessions.length;
    const key = [project.name, project.type, project.state, project.stage?.id, project.stage?.source, project.tokens.lifetime, crew, hidden, full, detailed].join("|");
    if (key === label.key) return;
    label.key = key;
    label.name.textContent = truncate(project.name);
    label.chip.textContent = STATE[project.state].label;
    label.more.textContent = hidden ? `+${hidden} more` : "";
    label.more.hidden = !hidden;
    label.chip.style.color = STATE[project.state].color;
    label.detail.textContent = [
      TYPE_NAME[project.type], stageText(project.stage), crewText(crew, hidden),
      project.stage && `≈${formatTokens(project.tokens.lifetime)} tokens`,
    ].filter(Boolean).join(" · ");
    label.root.classList.toggle("full", full);
    label.root.classList.toggle("detailed", detailed);
    label.root.classList.toggle("blocked", project.state === "permission");
    label.width = label.root.offsetWidth + ROOM.x;
    label.height = label.root.offsetHeight + ROOM.y;
  }

  function update({ places, heads, hiddenAt, camera, width, height, covered, picked }) {
    const where = new Map(places.map(([project, spot]) => [project.id, spot]));
    for (const [id, label] of labels) {
      if (!where.has(id)) {
        label.root.remove();
        labels.delete(id);
      }
    }
    const boxes = [];
    const rank = p => (picked.has(p.id) ? 0 : 1);
    const ordered = places.map(([project]) => project).sort((a, b) => rank(a) - rank(b) || byLabelPriority(a, b));
    for (const project of ordered) {
      if (!labels.has(project.id)) labels.set(project.id, build(container));
      const label = labels.get(project.id);
      // Details only on request: a taller label hides the workers behind it.
      const chosen = picked.has(project.id);
      write(label, project, isActive(project) || chosen, chosen, hiddenAt(project.id));
      point.copy(where.get(project.id)).project(camera);
      const anchor = (point.x * 0.5 + 0.5) * width;
      // Slid out from behind the panel rather than dropped: it may be the one
      // that says a session needs approval.
      const x = Math.min(anchor, width - covered - label.width / 2);
      const y = (-point.y * 0.5 + 0.5) * height - label.height / 2;
      if (point.z < 1 && x > 0 && anchor < width - covered && y > 0 && y < height) {
        boxes.push({ id: project.id, x, y, width: label.width, height: label.height });
      }
    }
    const inPixels = ({ x, y, z }) => ({ x: (x * 0.5 + 0.5) * width, y: (-y * 0.5 + 0.5) * height, z });
    const keepClear = heads.map(({ low, high, weight }) => {
      const bottom = inPixels(low.project(camera));
      const top = inPixels(high.project(camera));
      const size = Math.abs(bottom.y - top.y);
      return { x: top.x, y: (top.y + bottom.y) / 2, width: size, height: size, weight };
    });
    shown = placeLabels(boxes, keepClear, shown);
    for (const [id, label] of labels) {
      label.root.classList.toggle("shown", shown.has(id));
      if (shown.has(id)) {
        const { x, y } = shown.get(id);
        // On whole screen pixels: anywhere between, every letter is smeared.
        const left = wholePixels(x - (label.width - ROOM.x) / 2);
        const top = wholePixels(y - (label.height - ROOM.y) / 2);
        label.root.style.transform = `translate(${left}px, ${top}px)`;
      }
    }
    return shown.size;
  }

  return { update };
}
