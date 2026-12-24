// Eco mode: no clouds, no shadows, fewer pixels. On by itself on battery.

const KEY = "rafiq-world-eco";

// The user's own choice, or null to follow the battery.
function readChoice() {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === null ? null : saved === "on";
  } catch {
    return null;
  }
}

function saveChoice(on) {
  try {
    localStorage.setItem(KEY, on ? "on" : "off");
  } catch {
    // Storage can be switched off. The choice then lasts until the page closes.
  }
}

export const ecoWanted = ({ choice, onBattery }) => choice ?? onBattery;

// `apply(on)` runs once straight away and then whenever it changes.
export function createEco(button, apply) {
  let choice = readChoice();
  let onBattery = false;
  let on = null;

  function refresh() {
    const next = ecoWanted({ choice, onBattery });
    if (next === on) return;
    on = next;
    button.textContent = on ? "Eco: on" : "Eco: off";
    button.setAttribute("aria-pressed", String(on));
    apply(on);
  }

  button.addEventListener("click", () => {
    choice = !on;
    saveChoice(choice);
    refresh();
  });
  // Not every browser says; without it, Eco is just a switch.
  navigator.getBattery?.().then(battery => {
    const follow = () => {
      onBattery = !battery.charging;
      refresh();
    };
    battery.addEventListener("chargingchange", follow);
    follow();
  }).catch(() => {});
  refresh();
  return { isOn: () => on };
}
