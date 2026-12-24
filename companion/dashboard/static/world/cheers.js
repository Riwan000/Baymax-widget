// Says in words what a celebration is for.
import { STAGE_NAME } from "./palette.js";

const SHOWN_MS = 14000;
const MOST = 3;

export function createCheers(root, onSelect) {
  return function cheer(project) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "cheer";
    button.title = "Show it";
    const name = document.createElement("strong");
    name.textContent = project.name;
    button.append(name, ` reached stage ${project.stage.id}: ${STAGE_NAME[project.stage.id]}`);
    button.addEventListener("click", () => {
      button.remove();
      onSelect(project.id);
    });
    root.append(button);
    while (root.children.length > MOST) root.firstElementChild.remove();
    setTimeout(() => button.remove(), SHOWN_MS);
  };
}
