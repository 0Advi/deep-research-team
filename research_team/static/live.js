/** What goes on in the runs at work, for the first page. The list of runs only says that they are, so this
 *  listens to the events of a few of them, like the page of a run does, while their entries are in sight. */

import { stream } from "./api.js";
import { blank, reducers } from "./run/state.js";
import * as runs from "./runs.js";

const MOST = 2; // a browser opens no more than six connections to a server, for all its tabs together
const REST = 250; // ms between two drawings, because a run that is opened tells its whole past at once

const streams = new Map(); // run id -> { run, source }
const before = new Map(); // run id -> how it was when it was last on a page, for the moment until there is news
let timer;

/** A run as its events tell it, or undefined if nothing was heard of it yet. */
export function heard(id) {
  const run = streams.get(id)?.run;
  return run?.events ? run : before.get(id);
}

export const remember = (run) => before.set(run.id, run);

/** Listen to these runs and to no others. `changed` is called after there was news. */
export function listen(wanted, changed) {
  const ids = wanted.slice(0, MOST).map(({ id }) => id);
  for (const [id, { run, source }] of streams) {
    if (ids.includes(id)) continue;
    source.close();
    streams.delete(id);
    remember(run);
  }
  for (const run of wanted.slice(0, MOST)) if (!streams.has(run.id)) streams.set(run.id, open(run, changed));
}

function open(listed, changed) {
  const run = blank(listed);
  const source = stream(run.id);
  const soon = () => { timer ??= setTimeout(() => { timer = null; changed(); }, REST); };
  // How a run stands is for the list to say, so that everybody hears it at the same time.
  let asking;
  const ask = () => {
    clearTimeout(asking);
    asking = setTimeout(() => runs.refresh().catch(() => {}), REST);
  };
  source.onmessage = ({ data }) => {
    const event = JSON.parse(data);
    if (["draft", "judged", "checked"].includes(event.type)) return; // they come many times a second and change nothing here
    reducers[event.type]?.(run, event, event.at && event.at * 1000);
    run.events += 1;
    if (event.type === "status" && event.status !== "running") ask();
    soon();
  };
  source.addEventListener("end", () => {
    source.close();
    ask();
  });
  return { run, source };
}
