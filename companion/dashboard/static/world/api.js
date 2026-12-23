// The page's only way to the server: adds the token and never throws, so every
// caller has to look at `ok` instead of forgetting a catch.
const TIMEOUT_MS = 8000;
const RELOAD_GAP_MS = 15000;

function reloadForNewToken() {
  // The server restarted with a new token, and only a fresh page carries it.
  // Spaced out, so a server that keeps refusing can't cause a reload loop.
  const last = Number(sessionStorage.getItem("reloadedAt") || 0);
  if (Date.now() - last < RELOAD_GAP_MS) return;
  sessionStorage.setItem("reloadedAt", String(Date.now()));
  location.reload();
}

export function createApi(token) {
  // Resolves to { ok, status, data }. Status 0 means no answer came.
  return async function call(path, { method = "GET", body } = {}) {
    const headers = { "X-Rafiq-Token": token };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    try {
      const response = await fetch(path, {
        method, headers, signal: AbortSignal.timeout(TIMEOUT_MS),
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (response.status === 401) reloadForNewToken();
      return { ok: response.ok, status: response.status, data: await response.json() };
    } catch {
      return { ok: false, status: 0, data: null };
    }
  };
}
