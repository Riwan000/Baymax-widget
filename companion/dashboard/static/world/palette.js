// Colours and names shared by the scene, the labels and the page.

export const STATE = {
  permission: { label: "needs approval", color: "#ff5a4f" },
  editing: { label: "editing", color: "#ffd166" },
  running: { label: "running", color: "#35dc9a" },
  thinking: { label: "thinking", color: "#7fb8ff" },
  done: { label: "done", color: "#00a86b" },
  stale: { label: "no reply", color: "#a8b5b0" },
  idle: { label: "idle", color: "#7b8f88" },
  offline: { label: "offline", color: "#7b8f88" },
};

export const TYPE_ACCENT = {
  startup: "#2ee6c8",
  client: "#7fb8ff",
  side: "#ffb35c",
  research: "#b79cff",
  portfolio: "#ff8a7a",
  default: "#8fd9bd",
};

export const STAGE_NAME = {
  1: "discovery", 2: "requirements", 3: "PRD", 4: "design", 5: "foundation",
  6: "skeleton", 7: "building", 8: "prod-ready", 9: "stable",
};

export const STAGE_NOTE = { default: "stage assumed", manual: "set by you", stale: "last known" };

export function formatTokens(count) {
  if (count >= 1e6) return `${(count / 1e6).toFixed(count >= 1e7 ? 0 : 1)}M`;
  if (count >= 1e3) return `${(count / 1e3).toFixed(count >= 1e4 ? 0 : 1)}k`;
  return String(count);
}
