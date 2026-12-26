/** The server of the demonstration. It answers like the real one, from what was recorded when the app did real
 *  research (record.py). A question that was recorded can be asked again: then its research is played back, faster
 *  than it was. */

import { duration } from "./format.js";
import { Replay, timed } from "./run/replay.js";

const LASTS = 28; // seconds that a research takes here
const LIVE_ONLY = new Set(["draft", "judged", "checked"]); // the log of the real server leaves these out, too
const at = (path) => new URL(`../recorded/${path}`, import.meta.url).href;
const files = new Map(); // path -> promise of what is in it
const get = (path) => {
  if (!files.has(path)) {
    files.set(path, fetch(at(path)).then((reply) => {
      if (!reply.ok) throw new Error("This recording could not be loaded. Check your connection, then try again.");
      return reply.json();
    }).catch((error) => { files.delete(path); throw error; }));
  }
  return files.get(path);
};

const asked = []; // what was asked here: { run, of, speed, began, over }, the newest first
const again = (id) => asked.find(({ run }) => run.id === id);
const original = (id) => again(id)?.of ?? id;
const same = (text) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu)?.join(" ") ?? "";
const SORRY = "This page plays back research that was recorded, so it can’t do this. Run the app yourself, and it can.";

/** Ask a question that was recorded. */
async function ask({ question }) {
  const { runs } = await get("index.json"), known = runs.find((run) => same(run.question) === same(question ?? ""));
  if (!known) throw new Error("This page plays back recorded research, and this question isn’t among it. Take one of those below, or run the app yourself to ask anything.");
  const log = timed((await get(`${known.id}/run.json`)).events), real = log.findLast(({ event }) => event.type === "report").t;
  const run = { ...known, id: `${known.id}-${asked.length + 1}`, status: "running", created: new Date().toISOString(), brief: {} };
  const speed = Math.max(1, Math.round(real / LASTS));
  asked.unshift({ run, of: known.id, brief: known.brief, speed, began: performance.now(), over: false });
  tell(`The real research took ${duration(real)}. You see it ${speed > 1 ? `${speed} times faster` : "as fast as it was"}.`);
  return run;
}

/** Where words stand in the reports and their quotes, as finder.py finds them. */
async function search({ words }) {
  const wanted = words.toLowerCase().split(/\s+/).filter(Boolean), found = [];
  if (!wanted.length) return { runs: [], documents: [] };
  for (const run of (await get("index.json")).runs) {
    const report = (await get(`${run.id}/run.json`)).events.findLast(({ type }) => type === "report");
    const look = (kind, part, title, text) => {
      const plain = text.replace(/\s*\[[\d, ]+\]/g, "").replace(/[*`#]/g, ""), low = plain.toLowerCase();
      if (!wanted.some((word) => low.includes(word)) || !wanted.every((word) => `${low} ${title} ${run.question}`.toLowerCase().includes(word))) return;
      const start = Math.max(0, low.indexOf(wanted.find((word) => low.includes(word))) - 50);
      found.push({ run: run.id, question: run.question, created: run.created, kind, part, title, text: `${start ? "… " : ""}${plain.slice(start, start + 170)}${plain.length > start + 170 ? " …" : ""}`, reports: 1 });
    };
    let heading = -1, title = "";
    for (const block of report.report.split(/\n\s*\n|\n(?=#)/)) {
      const [first, ...rest] = block.split("\n");
      if (/^#+\s/.test(first)) { heading += 1; title = first.replace(/^#+\s+/, ""); }
      const text = /^#+\s/.test(first) ? rest.join(" ") : block;
      if (text.trim()) look("report", `h${heading}`, title, text.replace(/\n/g, " "));
    }
    for (const source of report.sources) for (const { quote } of source.evidence) look("quote", `source-${source.n}`, source.title, quote);
  }
  return { runs: found.slice(0, 24), documents: [] };
}

const ANSWERS = [
  [/^session$/, () => ({ signed_in: true, has_password: true, can_set_up: false })],
  [/^runs$/, async () => [...asked.map(({ run }) => run), ...(await get("index.json")).runs]],
  [/^models$/, async () => (await get("index.json")).models],
  [/^documents$/, () => []],
  [/^settings$/, () => ({ awake: false, can_stay_awake: false, shelf: null })],
  [/^runs\/([^/]+)\/pages$/, () => []], // these belong to others
  [/^runs\/([^/]+)\/trace$/, async ([, id]) => (again(id)?.over === false ? [] : (await get(`${original(id)}/run.json`)).trace)],
  [/^runs\/([^/]+)\/trace\/([^/]+)$/, async ([, id, span]) => (await get(`${original(id)}/words.json`))[span]],
];
const POSTS = [[/^runs$/, (_, body) => ask(body)], [/^search$/, (_, body) => search(body)]];

export async function api(path, { method = "GET", json } = {}) {
  for (const [pattern, answer] of { GET: ANSWERS, POST: POSTS }[method] ?? []) {
    const found = path.match(pattern);
    if (found) return structuredClone(await answer(found, json));
  }
  throw new Error(SORRY);
}

export const post = (path, json) => api(path, { method: "POST", json });
export const remove = (path) => api(path, { method: "DELETE" });
export const signOut = async () => {};
export const file = (id, name) => at(`${original(id)}/${name}`);

/** Looks like an EventSource. Of recorded research it tells the whole log at once, and what was asked here it plays. */
class Stream {
  constructor(id) {
    this.ends = [];
    this.readyState = EventSource.CONNECTING;
    get(`${original(id)}/run.json`).then(({ events }) => (this.closed ? null : this.begin(events, again(id))))
      .catch(() => { this.readyState = EventSource.CLOSED; this.onerror?.(); });
  }
  begin(events, here) {
    this.readyState = EventSource.OPEN;
    if (!here || here.over) {
      this.onopen?.();
      events.filter(({ type }) => !LIVE_ONLY.has(type)).forEach((event, i) => this.onmessage?.({ data: JSON.stringify(event), lastEventId: String(i + 1) }));
      return this.end();
    }
    const log = timed(events.slice(0, events.findLastIndex(({ type }) => type === "status") + 1));
    this.inner = new Replay(log, { speed: here.speed });
    this.inner.onopen = () => {
      this.onopen?.();
      this.inner.seek(((performance.now() - here.began) / 1000) * here.speed); // somebody may come back to it
    };
    this.inner.onmessage = (message) => this.onmessage?.(message);
    this.inner.addEventListener("end", () => {
      Object.assign(here, { over: true });
      Object.assign(here.run, { status: "done", brief: here.brief });
      this.end();
    });
  }
  end() {
    for (const heard of this.ends) heard();
  }
  addEventListener(name, heard) {
    if (name === "end") this.ends.push(heard);
  }
  close() {
    this.closed = true;
    this.readyState = EventSource.CLOSED;
    this.inner?.close();
  }
}
export const stream = (id) => new Stream(id);

/** Say something in the bar on top. */
function tell(text) {
  const line = document.getElementById("edition-how");
  if (line) line.textContent = text;
}
get("index.json").then(({ runs: [run] }) =>
  tell(`Take one of the questions and watch the team work. It ran with ${run.model.replace(/^\w+: /, "")} on a laptop.`)).catch(() => {});
