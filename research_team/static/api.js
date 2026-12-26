/** Calls to the server. */

const tabs = new BroadcastChannel("session");
tabs.onmessage = () => leave();

/** Forget everything this page holds, and go back to signing in. Reloading is the one way that
 *  surely leaves nothing private behind: no text, no data, no open stream. */
function leave() {
  document.body.replaceChildren(); // at once, in case the server is slow to answer
  document.title = "Research team";
  location.reload();
}

export async function api(path, options = {}) {
  if (options.json) {
    options.body = JSON.stringify(options.json);
    options.headers = { "Content-Type": "application/json" };
  }
  const response = await fetch(`/api/${path}`, options).catch(() => {
    throw new Error("The server is not answering. Check that it is still running, then try again.");
  });
  const body = await response.text();
  if (!response.ok) {
    if (response.status === 401 && path !== "session") {
      leave();
      return new Promise(() => {}); // whoever asked is about to be gone too
    }
    let detail;
    try { detail = JSON.parse(body).detail; } catch { /* not JSON */ }
    throw new Error(typeof detail === "string" ? detail
      : `The server could not do this (error ${response.status}). Try again.`);
  }
  return body ? JSON.parse(body) : null;
}

/** The events of a run, as they happen. */
export const stream = (id) => new EventSource(`/api/runs/${id}/events`);

/** Where a file of a run can be saved from. */
export const file = (id, name) => `/api/runs/${id}/${name}`;

export const post = (path, json) => api(path, { method: "POST", json });
export const remove = (path) => api(path, { method: "DELETE" });

export async function signOut() {
  await remove("session");
  tabs.postMessage("signed out"); // the other tabs hold private text too
  history.replaceState(null, "", "/");
  leave();
}
