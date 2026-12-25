/** Everything asked so far, newest first. The list keeps itself up to date and says what changed. */

import { api, post } from "./api.js";

const POLL = 5000;
const watchers = new Set();
let runs = [];
let streaming = null; // the run on screen reports its own changes
let edits = 0; // how often the list was changed from here
let timer;

export const all = () => runs;
export const find = (id) => runs.find((run) => run.id === id);

/** Call `watcher(news)` after every change. `news` holds the runs whose status is new. */
export const watch = (watcher) => watchers.add(watcher);

function changed(news = []) {
  for (const watcher of watchers) watcher(news);
  clearTimeout(timer);
  if (runs.some((run) => run.status === "running" && run.id !== streaming)) {
    timer = setTimeout(() => refresh().catch(() => changed()), POLL);
  }
}

export async function refresh() {
  const before = edits;
  const latest = await api("runs");
  // Something changed here while the answer was on its way, so it is out of date.
  if (edits !== before) return refresh();
  const news = latest.filter((run) => find(run.id) && find(run.id).status !== run.status);
  runs = latest;
  changed(news);
}

/** Ask a new question and go to its page. */
export async function start(body) {
  const run = await post("runs", body);
  edits += 1;
  runs = [run, ...runs];
  changed();
  location.hash = run.id;
}

export function drop(id) {
  edits += 1;
  runs = runs.filter((run) => run.id !== id);
  changed();
}

export function setStatus(id, status) {
  const run = find(id);
  if (!run || run.status === status) return;
  edits += 1;
  run.status = status;
  changed([run]);
}

export function setStreaming(id) {
  streaming = id;
  changed();
}
