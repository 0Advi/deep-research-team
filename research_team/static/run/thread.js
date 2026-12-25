/** The thread: the pipeline drawn as a line that forks for the researchers and joins again.
 *  It is sketched in pencil and inked as the work gets done. */

import { el, svg } from "../dom.js";
import { duration, plural } from "../format.js";
import { headings } from "./report.js";
import { stages } from "./stages.js";
import { kept } from "./state.js";
import { reusable } from "./version.js";
import { doing } from "./work.js";

const X = 9, Y = 11, FORK = 20; // where the first line runs, the height of a mark in its row, of a fork
const spacing = (count) => (count > 5 ? 8 : 13);
const x = (i, count) => X + i * spacing(count);
const STATES = { todo: "Not started", live: "Working", yours: "Your turn", paused: "Stopped", failed: "Failed", done: "Done" };

const line = (at, from, to, inked) =>
  svg("line", { x1: at, x2: at, y1: from, y2: to, class: inked ? "ink" : null });

/** One step's mark: a dot for an agent, a diamond for the reader. */
function mark(at, state, kind, r = 5) {
  const shape = kind === "you"
    ? svg("rect", { x: at - r, y: Y - r, width: 2 * r, height: 2 * r, transform: `rotate(45 ${at} ${Y})` })
    : svg("circle", { cx: at, cy: Y, r });
  shape.setAttribute("class", `mark ${kind === "you" ? "you " : ""}${state}`);
  const halo = (state === "live" || state === "yours") && svg("circle", { cx: at, cy: Y, r: 9, class: `halo ${state}` });
  const cross = state === "failed" && svg("path", { d: `M${at - 2.5} ${Y - 2.5}l5 5m0-5l-5 5`, class: "cross" });
  return [halo, shape, cross];
}

const drawing = (...parts) => svg("svg", { "aria-hidden": "true" }, parts);

/** Lines that leave one point for each lane, or come together again. */
function fork(lanes, inked, joining) {
  return el("li", { class: "fork", "aria-hidden": "true" }, drawing(lanes.map((lane, i) => {
    const at = x(i, lanes.length);
    const [from, to] = joining ? [at, X] : [X, at];
    return svg("path", { class: inked(lane) ? "ink" : null,
      d: `M${from} 0C${from} ${FORK * 0.6} ${to} ${FORK * 0.4} ${to} ${FORK}` });
  })));
}

const started = (item) => item !== null && item.state !== "todo";
const done = (item) => item?.state === "done";

/** `item.to` is the part of the page that the row leads to, if it isn't called like the row itself. */
function row(run, item, art) {
  const { to = item.id } = item;
  const text = [
    el("span", { class: "who" }, item.name),
    run && el("span", { class: "sr" }, ` ${STATES[item.state]}. `),
    item.note && el("span", { class: "what" }, item.note),
    item.strokes,
    item.since && el("time", { "data-since": item.since }, duration((Date.now() - item.since) / 1000, true)),
  ];
  return el("li", { class: `stage ${item.state}`, "data-key": item.id }, art,
    run && to && item.state !== "todo" ? el("a", { href: `#${run.id}/${to}` }, text) : el("div", {}, text));
}

/** What came back, in words and as strokes of the highlighter: one for each quote that was kept. */
function brought(run, lanes) {
  const good = lanes.reduce((sum, lane) => sum + kept(run, lane), 0);
  const out = lanes.reduce((sum, lane) => sum + (lane.findings?.length ?? 0), 0) - good;
  const many = (length, className) => Array.from({ length }, () => el("i", { class: className }));
  return good + out === 0 ? { note: (lanes.length === 1 && lanes[0].note) || "Found nothing usable" } : {
    note: `${plural(good, "quote")} kept${out ? `, ${out} out` : ""}`,
    strokes: el("span", { class: `strokes${good + out > 10 ? " many" : ""}`, "aria-hidden": "true" },
      many(good), many(out, "out")),
  };
}

function laneRow(run, lanes, i) {
  const lane = lanes[i], count = lanes.length;
  const art = drawing(
    lanes.map((other, j) => {
      // A lane is inked down to its researcher once it has started, and on to the reviewer when done.
      const above = started(other) && (j >= i || done(other));
      const below = done(other) || (started(other) && j > i);
      return [line(x(j, count), 0, Y, above), line(x(j, count), Y, "100%", below)];
    }),
    mark(x(i, count), lane.state));
  const now = lane.state === "live" ? doing(lane) : null;
  return row(run, {
    id: `q${lane.id}`, name: lane.question, state: lane.state, since: now?.at,
    note: now?.text ?? { failed: "Failed", paused: "Stopped" }[lane.state] ?? "Waiting to start",
    ...(lane.state === "done" && brought(run, [lane])),
  }, art);
}

/** A round in one row: a sketch before it starts, and a summary once it has been reviewed. */
function roundRow(run, stage, over) {
  const { lanes } = stage, count = lanes.length;
  const art = drawing(lanes.map((_, i) => [
    line(x(i, count), 0, "100%", over),
    mark(x(i, count), over ? "done" : "todo", "round", spacing(count) > 8 ? 5 : 2)]));
  return row(run, over ? { ...stage, to: `q${lanes[0].id}`, ...brought(run, lanes) } : stage, art);
}

/** The rows of the thread. Without a run it is only a sketch, and nothing in it is a link. */
export function thread(run, list = stages(run)) {
  return list.map((stage, i) => {
    const next = list[i + 1];
    if (stage.kind !== "round") {
      return row(run, stage, drawing(
        i > 0 && line(X, 0, Y, started(stage)),
        next && line(X, Y, "100%", done(stage)),
        mark(X, stage.state, stage.kind)));
    }
    const { lanes } = stage;
    const sketched = lanes[0] === null, over = stage.reused || next?.state === "done";
    return [fork(lanes, started, false),
      sketched || over ? roundRow(run, stage, over) : lanes.map((_, n) => laneRow(run, lanes, n)),
      fork(lanes, done, true)];
  });
}

/** How far text must stay clear of the lines. */
export const gutter = (list) => {
  const most = Math.max(1, ...list.map((stage) => stage.lanes?.length ?? 1));
  return x(most - 1, most) + X + 8;
};

/** The parts of a finished report, as [{ id, text, deep }]. */
export const parts = (run) => [...headings(run),
  run.disagreements.length > 0 && { id: "disputes", text: "Where sources disagree" },
  run.sources.length > 0 && { id: "sources", text: "Sources" },
  run.sources.length > 0 && { id: "follow", text: "Ask about this report" },
  reusable(run) && { id: "version", text: "Make a new version" },
  { id: "work", text: "How it was researched" }].filter(Boolean);

/** Links to them. */
export function contents(run, here) {
  if (run.report === null) return null;
  return parts(run).map(({ id, text, deep }) => el("li", { "data-key": id, class: deep && "deep" },
    el("a", { href: `#${run.id}/${id}`, "aria-current": id === here && "location" }, el("span", { dir: "auto" }, text))));
}
