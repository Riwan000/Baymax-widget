// Project names over the buildings, as ordinary text elements so they stay
// sharp at any zoom.
import { Vector3 } from "./three.module.js";
import { visibleLabels } from "./layout.js";
import { STAGE_NAME, STAGE_NOTE, STATE, formatTokens } from "./palette.js";
import { byLabelPriority, isActive } from "./state.js";

const MAX_NAME = 26;
const truncate = name => (name.length > MAX_NAME ? `${name.slice(0, MAX_NAME - 1)}…` : name);

function build(container) {
  const root = document.createElement("div");
  const name = document.createElement("span");
  const chip = document.createElement("span");
  const detail = document.createElement("div");
  root.className = "label";
  name.className = "name";
  chip.className = "chip";
  detail.className = "detail";
  root.append(name, chip, detail);
  container.append(root);
  return { root, name, chip, detail, key: "", width: 0, height: 0 };
}

export function createLabels(container) {
  const labels = new Map();
  const point = new Vector3();

  function write(label, project, full) {
    const key = [project.name, project.state, project.stage.id, project.stage.source, project.tokens.lifetime, full].join("|");
    if (key === label.key) return;
    label.key = key;
    label.name.textContent = truncate(project.name);
    label.chip.textContent = STATE[project.state].label;
    label.chip.style.color = STATE[project.state].color;
    const note = STAGE_NOTE[project.stage.source];
    label.detail.textContent =
      `S${project.stage.id} ${STAGE_NAME[project.stage.id]}${note ? ` (${note})` : ""} · ≈${formatTokens(project.tokens.lifetime)} tokens`;
    label.root.classList.toggle("full", full);
    label.root.classList.toggle("blocked", project.state === "permission");
    label.width = label.root.offsetWidth + 6;
    label.height = label.root.offsetHeight + 2;
  }

  function update({ projects, buildings, camera, width, height, picked }) {
    for (const [id, label] of labels) {
      if (!projects.has(id)) {
        label.root.remove();
        labels.delete(id);
      }
    }
    const boxes = [];
    const rank = p => (picked.has(p.id) ? 0 : 1);
    const ordered = [...projects.values()].sort((a, b) => rank(a) - rank(b) || byLabelPriority(a, b));
    for (const project of ordered) {
      if (!labels.has(project.id)) labels.set(project.id, build(container));
      const label = labels.get(project.id);
      write(label, project, isActive(project) || picked.has(project.id));
      point.copy(buildings.get(project.id).label).project(camera);
      const x = (point.x * 0.5 + 0.5) * width;
      const y = (-point.y * 0.5 + 0.5) * height - label.height / 2;
      if (point.z < 1 && x > 0 && x < width && y > 0 && y < height) {
        boxes.push({ id: project.id, x, y, width: label.width, height: label.height });
      }
    }
    const shown = visibleLabels(boxes);
    const spots = new Map(boxes.map(box => [box.id, box]));
    for (const [id, label] of labels) {
      label.root.classList.toggle("shown", shown.has(id));
      const box = spots.get(id);
      if (box) label.root.style.transform = `translate(-50%, -50%) translate(${box.x.toFixed(1)}px, ${box.y.toFixed(1)}px)`;
    }
    return shown.size;
  }

  return { update };
}
