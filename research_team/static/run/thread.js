/** The line: it runs from one of the team to the next, splits for the researchers, who work at the same
 *  time, and comes together again. Every stretch has the ink of whoever worked on it, and what is still
 *  to come is dotted. */

import { el, svg } from "../dom.js";
import { RECORDED } from "../edition.js";
import { duration, plural } from "../format.js";
import { sign } from "../icons.js";
import { headings } from "./report.js";
import { stages } from "./stages.js";
import { kept } from "./state.js";
import { reusable } from "./version.js";
import { doing } from "./work.js";
import { holds } from "./map.js";
import { recorded } from "./trace.js";

const TRUNK = 14, Y = 14, FORK = 26; // where the first line runs, the height of a sign in its row, of a fork
const spacing = (count) => Math.min(17, 76 / (count - 1)); // however many researchers there are
const x = (i, count) => (i ? TRUNK + i * spacing(count) : TRUNK);
const beside = (count) => ({ "--clear": `${x(count - 1, count) + TRUNK + (count > 1 ? 9 : 14)}px` }); // where words are clear of the lanes
const STATES = { todo: "Not started", live: "Working", yours: "Your turn", paused: "Stopped", failed: "Failed", done: "Done" };

const drawing = (...parts) => svg("svg", { class: "way", "aria-hidden": "true" }, parts);
const ink = (kind, inked) => (inked ? `ink by-${kind}` : null);
// Every piece reaches a little into the next one, so that no gap shows between them.
const line = (at, from, to, kind, inked) =>
  svg("line", { x1: at, x2: at, y1: from, y2: to === Y ? Y + 1 : to, class: ink(kind, inked) });

/** Lines that leave one point for each lane, or come together again. */
function fork(lanes, inked, joining) {
  return el("li", { class: "fork", "aria-hidden": "true" }, drawing(lanes.map((lane, i) => {
    const at = x(i, lanes.length);
    const [from, to] = joining ? [at, TRUNK] : [TRUNK, at];
    return svg("path", { class: ink("round", inked(lane)),
      d: `M${from} 0C${from} ${FORK * 0.6} ${to} ${FORK * 0.4} ${to} ${FORK}v1` });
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
  return el("li", { class: `stage by-${item.kind} ${item.state ?? ""}`, "data-key": item.id, "data-kin": `${run ? "part" : "stop"}-${item.id}`,
    vars: beside(item.count ?? 1) },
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
    id: `q${lane.id}`, kind: "round", count, name: lane.question, state: lane.state, since: now?.at,
    note: now?.text ?? { failed: "Failed", paused: "Stopped" }[lane.state] ?? "Waiting to start",
    ...(lane.state === "done" && brought(run, [lane])),
  }, art, el("span", { class: "at", vars: { "--x": `${x(i, count)}px` } }, sign("round", lane.state, lane.id)));
}

/** A round in one row: a sketch before it starts, and a summary once it has been reviewed. */
function roundRow(run, stage, over) {
  const { lanes } = stage, count = lanes.length, inked = over || !run;
  const art = drawing(lanes.map((_, i) => [
    line(x(i, count), 0, "100%", "round", inked),
    svg("circle", { cx: x(i, count), cy: Y, r: Math.min(5.5, spacing(count) / 2 - 1), class: ink("round", inked),
      "data-kin": `lane-${i + 1}` })])); // the question for this researcher answers to it (questions.js)
  return row(run, { ...stage, count, ...(over && { to: `q${lanes[0].id}`, ...brought(run, lanes) }) }, art);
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

/** The same line lying down, for the first page. Whoever is left out keeps a small stop on it, so that the
 *  line only makes room when they join. Each stop tells what it is for, unless the line is only a picture.
 *  The Tab key stops at the first one, and arrow keys go on from there (home.js). */
export function route(list, picture = false) {
  let last; // whose ink the line has where it passes a stop
  return list.map(({ id, kind, name, note, off, lanes }, i) => {
    if (!off) last = kind;
    const stop = [
      lanes ? lanes.map((_, n) => sign("round", "done", n + 1)) : sign(kind, off ? "todo" : "done"),
      el("span", { class: "who" }, name)];
    const alone = lanes?.length === 1;
    return el("li", { class: `stage by-${kind}${off ? " off" : ""}${alone ? " alone" : ""}`, "data-key": id, "data-kin": `stop-${id}` },
      lanes && !alone
        ? svg("svg", { class: "way", viewBox: "0 0 100 72", preserveAspectRatio: "none", "aria-hidden": "true" },
          [6, 26, 46, 66].map((y) => svg("path", { class: "ink", d: `M0 36C12 36 10 ${y} 22 ${y}H76C90 ${y} 88 36 100 36` })))
        : drawing(i < list.length - 1 && svg("line", { x1: off && i > 0 ? 0 : 16, x2: "100%", y1: 36, y2: 36, class: `ink by-${last}` })),
      picture ? stop : [
        el("button", { type: "button", class: "bare stop", tabindex: i > 0 && "-1", "aria-describedby": `does-${id}` }, stop),
        el("span", { class: "what", id: `does-${id}`, role: "tooltip" }, note, off && ". Takes part if you choose so above")]);
  });
}

/** How far a run is, one piece for each of the team and for each researcher. */
export const pieces = (list) => list.flatMap(({ id, kind, state, lanes }) =>
  (lanes?.[0] ? lanes.map((lane) => [lane.state, `${id}-${lane.id}`]) : [[state, id]]).map(([how, key]) =>
    el("i", { class: `by-${kind} ${how}`, "data-key": key })));

/** The parts of a finished report, as [{ id, text, deep, tool }]. What comes after the text is there to do something
 *  `with` the report. */
export const parts = (run) => [...headings(run),
  run.disagreements.length > 0 && { id: "disputes", text: "Where sources disagree" },
  run.sources.length > 0 && { id: "sources", text: "Sources" },
  holds(run) && { id: "map", text: "What holds it up", tool: true },
  run.sources.length > 0 && (!RECORDED || run.answers.length > 0) && { id: "follow", text: RECORDED ? "Asked about it" : "Ask about this report", tool: true },
  reusable(run) && { id: "version", text: "Make a new version", tool: true },
  run.status === "done" && !RECORDED && { id: "again", text: "Look again", tool: true },
  { id: "work", text: "How it was researched", tool: true },
  recorded(run) && { id: "trace", text: "Every step", tool: true }].filter(Boolean);

/** Links to them. */
export function contents(run, here) {
  if (run.report === null) return null;
  const list = parts(run), at = list.findIndex(({ id }) => id === here);
  return list.map(({ id, text, deep, tool }, i) => el("li", { "data-key": id, class: `${deep ? "deep" : ""}${tool ? "tool" : ""}${i < at ? " read" : ""}` },
    el("a", { href: `#${run.id}/${id}`, "aria-current": id === here && "location" }, el("span", { dir: "auto" }, text))));
}
