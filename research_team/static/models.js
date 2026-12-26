/** What the page knows about models: which one is chosen, which ones there are, and how long they take.
 *  The page about them is models-page.js. A model is written as "provider:name". */

import { api } from "./api.js";
import { el, patch } from "./dom.js";
import { duration } from "./format.js";

const SOON = 1000; // ms until the next look while something is downloading
const watchers = new Set();
let known = null, timer;

/** Call `watcher(known)` now, if anything is known, and after every change. */
export function watch(watcher) {
  watchers.add(watcher);
  if (known) watcher(known);
}

export async function refresh() {
  known = await api("models");
  for (const watcher of watchers) watcher(known);
  clearTimeout(timer);
  const busy = known.downloads.some(({ error }) => !error);
  if (busy) timer = setTimeout(() => refresh().catch(() => {}), document.hidden ? 5 * SOON : SOON);
}

/** Have the team work with this model from now on, and the researchers with another one if one is given. */
export async function choose(team, researchers = "") {
  await api("models", { method: "PUT", json: { team, researchers } });
  await refresh();
}

/** The name as people say it: "qwen3:4b" for "ollama:qwen3:4b", or "deepseek-v4" for "openrouter:deepseek/deepseek-v4". */
export const short = (id) => {
  const name = id.slice(id.indexOf(":") + 1).trim();
  return id.startsWith("demo:") ? "demo mode" : (name.startsWith("hf.co/") ? name : name.replace(/^.*\//, "")).replace(/:latest$/, "");
};

/** The models to choose from, in groups: [{ name, models: [{ id, name }] }]. */
export function groups({ local, providers }, chosen = "") {
  const list = [
    { name: "On this computer", models: local.models.filter(({ usable }) => usable) },
    ...providers.filter(({ id, ready }) => ready && id !== "demo"),
    { name: "Without AI", models: [{ id: "demo:rules", name: "Demo mode" }] },
  ].filter(({ models }) => models.length > 0);
  // It may be gone, or Ollama may not be running. It is still the one that is chosen.
  if (chosen && !list.some(({ models }) => models.some(({ id }) => id === chosen))) {
    list.unshift({ name: "Not there right now", models: [{ id: chosen, name: short(chosen) }] });
  }
  return list;
}

/** Fill a <select> with them. `first` is an entry in front of the groups, as [value, text]. */
export function fill(select, chosen, first = null) {
  if (!known) return;
  const option = (value, text) => el("option", { value, "data-key": value || "first" }, text);
  patch(select, first && option(...first), groups(known, chosen).map(({ name, models }) =>
    el("optgroup", { label: name, "data-key": name }, models.map((model) => option(model.id, short(model.id) === "demo mode" ? "Demo mode" : short(model.id))))));
  select.value = chosen;
}

const pickers = new Map(); // key -> <select>

/** A <select> with all models that keeps up with what there is. The same `key` gives the same one, so that
 *  a page which is drawn again keeps what the reader chose. */
export function picker(key, chosen, name) {
  if (!pickers.has(key)) {
    const select = el("select", { "aria-label": name });
    pickers.set(key, select);
    el("span", { class: "select" }, select);
    watch(() => fill(select, select.value || chosen));
  }
  return pickers.get(key);
}

/** How many seconds the last few reports took with this model, the newest last. */
export const past = (id, depth = "normal") => (known?.times?.[id]?.[depth] ?? []).slice(-5);

/** The middle one of them in words, or nothing. */
export function pace(id, depth) {
  const times = past(id, depth).sort((a, b) => a - b);
  return times.length ? duration(times[Math.floor(times.length / 2)]) : "";
}

/** Whether the team may read the owner's documents with this model: they stay on this computer, unless the
 *  owner shares them with providers. */
export const reads = (id) => !known || known.share_documents || known.home.includes(id);
