/** The line: it runs from one of the team to the next, splits for the researchers, who work at the same
 *  time, and comes together again. Every stretch has the ink of whoever worked on it, and what is still
 *  to come is dotted. */

import { el, svg } from "../dom.js";
import { duration, plural } from "../format.js";
import { icon, sign } from "../icons.js";
import { headings } from "./report.js";
import { stages } from "./stages.js";
import { kept } from "./state.js";
import { reusable } from "./version.js";
import { doing } from "./work.js";

const TRUNK = 14, Y = 14, FORK = 26; // where the first line runs, the height of a sign in its row, of a fork
const spacing = (count) => Math.min(17, 76 / (count - 1)); // however many researchers there are
const x = (i, count) => (i ? TRUNK + i * spacing(count) : TRUNK);
const STATES = { todo: "Not started", live: "Working", yours: "Your turn", paused: "Stopped", failed: "Failed", done: "Done" };

const drawing = (...parts) => svg("svg", { class: "way", "aria-hidden": "true" }, parts);
const ink = (kind, inked) => (inked ? `ink by-${kind}` : null);
const line = (at, from, to, kind, inked) =>
  svg("line", { x1: at, x2: at, y1: from, y2: to, class: ink(kind, inked) });

/** Lines that leave one point for each lane, or come together again. */
function fork(lanes, inked, joining) {
  return el("li", { class: "fork", "aria-hidden": "true" }, drawing(lanes.map((lane, i) => {
    const at = x(i, lanes.length);
    const [from, to] = joining ? [at, TRUNK] : [TRUNK, at];
    return svg("path", { class: ink("round", inked(lane)),
      d: `M${from} 0C${from} ${FORK * 0.6} ${to} ${FORK * 0.4} ${to} ${FORK}` });
  })));
}

const started = (item) => item === null || item.state !== "todo";
const done = (item) => item === null || item.state === "done";

/** `item.to` is the part of the page that the row leads to, if it isn't called like the row itself. */
function row(run, item, ...art) {
  const { to = item.id } = item;
  const text = [
    el("span", { class: "who" }, item.name),
    run && el("span", { class: "sr" }, ` ${STATES[item.state]}. `),
    item.note && el("span", { class: "what" }, item.note),
    item.strokes,
    item.since && el("time", { "data-since": item.since }, duration((Date.now() - item.since) / 1000, true)),
  ];
  return el("li", { class: ["stage", `by-${item.kind}`, item.state, item.className].filter(Boolean).join(" "), "data-key": item.id },
    art, run && to && item.state !== "todo" ? el("a", { href: `#${run.id}/${to}` }, text) : el("div", {}, text));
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
  const art = drawing(lanes.map((other, j) => {
    // A lane is inked down to its researcher once it has started, and on to the reviewer when done.
    const above = started(other) && (j >= i || done(other));
    const below = done(other) || (started(other) && j > i);
    return [line(x(j, count), 0, Y, "round", above), line(x(j, count), Y, "100%", "round", below)];
  }));
  const now = lane.state === "live" ? doing(lane) : null;
  return row(run, {
    id: `q${lane.id}`, kind: "round", className: "lane", name: lane.question, state: lane.state, since: now?.at,
    note: now?.text ?? { failed: "Failed", paused: "Stopped" }[lane.state] ?? "Waiting to start",
    ...(lane.state === "done" && brought(run, [lane])),
  }, art, el("span", { class: "at", vars: { "--x": `${x(i, count)}px` } }, sign("round", lane.state, lane.id)));
}

/** A round in one row: a sketch before it starts, and a summary once it has been reviewed. */
function roundRow(run, stage, over) {
  const { lanes } = stage, count = lanes.length, inked = over || !run;
  const art = drawing(lanes.map((_, i) => [
    line(x(i, count), 0, "100%", "round", inked),
    svg("circle", { cx: x(i, count), cy: Y, r: Math.min(5.5, spacing(count) / 2 - 1), class: ink("round", inked) })]));
  return row(run, { ...stage, className: "lane", ...(over && { to: `q${lanes[0].id}`, ...brought(run, lanes) }) }, art);
}

/** The rows of the line. Without a run it only tells who comes after whom, and nothing in it is a link. */
export function thread(run, list = stages(run)) {
  return list.map((stage, i) => {
    const before = list[i - 1], next = list[i + 1];
    if (stage.kind !== "round") {
      return row(run, stage, drawing(
        before && line(TRUNK, 0, Y, before.kind, !run || started(stage)),
        next && line(TRUNK, Y, "100%", stage.kind, !run || done(stage))),
      sign(stage.kind, stage.state));
    }
    const { lanes } = stage;
    const sketched = lanes[0] === null, over = !sketched && (stage.reused || next?.state === "done");
    return [fork(lanes, sketched ? () => !run : started, false),
      sketched || over ? roundRow(run, stage, over) : lanes.map((_, n) => laneRow(run, lanes, n)),
      fork(lanes, sketched ? () => !run : done, true)];
  });
}

/** The same line lying down, for the first page. */
export const route = (list) => list.map((stage, i) => el("li", { class: `stage by-${stage.kind}`, "data-key": stage.id },
  stage.lanes
    ? [svg("svg", { class: "way", viewBox: "0 0 100 72", preserveAspectRatio: "none", "aria-hidden": "true" },
      stage.lanes.map((_, n) => svg("path", { class: "ink", d: `M0 36C12 36 10 ${n * 22 + 3} 22 ${n * 22 + 3}H76C90 ${n * 22 + 3} 88 36 100 36` }))),
    stage.lanes.map((_, n) => sign("round", "done", n + 1))]
    : [drawing(i < list.length - 1 && svg("line", { x1: 16, x2: "100%", y1: 36, y2: 36, class: "ink" })), sign(stage.kind)],
  el("span", { class: "who" }, stage.name),
  el("span", { class: "what" }, stage.note)));

/** How far text beside the lanes must stay clear of them. */
export const gutter = (list) => {
  const most = Math.max(1, ...list.map((stage) => stage.lanes?.length ?? 1));
  return x(most - 1, most) + TRUNK + 9;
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
