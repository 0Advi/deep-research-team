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

/** What a run waits for, "plan" or "evidence", or else its status. */
export const stateOf = (run) => run.waits_for ?? run.status;

/** Which place a run has that waits for others: "In line, next" or "In line, third". */
export const inLine = (run) => `In line${run?.place ? `, ${["next", "second", "third"][run.place - 1] ?? `${run.place}th`}` : ""}`;

/** Call `watcher(news)` after every change. `news` holds the runs whose state is new. */
export const watch = (watcher) => watchers.add(watcher);

function changed(news = []) {
  for (const watcher of watchers) watcher(news);
  clearTimeout(timer);
  if (runs.some((run) => ["running", "queued"].includes(run.status) && run.id !== streaming)) {
    timer = setTimeout(() => refresh().catch(() => changed()), POLL);
  }
}

export async function refresh() {
  const before = edits;
  const latest = await api("runs");
  // Something changed here while the answer was on its way, so it is out of date.
  if (edits !== before) return refresh();
  const news = latest.filter((run) => find(run.id) && stateOf(find(run.id)) !== stateOf(run));
  runs = latest;
  changed(news);
}

/** Ask a new question, or something else that starts a run. */
export async function add(body, path = "runs") {
  const run = await post(path, body);
  edits += 1;
  runs = [run, ...runs];
  changed();
  return run;
}

/** The same, and go to its page. */
export async function start(body, path) {
  location.hash = (await add(body, path)).id;
}

export function drop(id) {
  edits += 1;
  runs = runs.filter((run) => run.id !== id);
  changed();
}

export function setStatus(id, status, waitsFor = null) {
  const run = find(id);
  if (!run || stateOf(run) === (waitsFor ?? status)) return;
  edits += 1;
  Object.assign(run, { status, waits_for: waitsFor });
  changed([run]);
}

export function setStreaming(id) {
  streaming = id;
  changed();
}
