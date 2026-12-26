/** Every step of the team on a time line: each call of a model, each search and each page, and on demand the very
 *  words that a model got and gave. The server records them (trace.py). */

import { api } from "../api.js";
import { el } from "../dom.js";
import { duration, number, plural } from "../format.js";
import { icon, sign } from "../icons.js";

const PAUSE = 2; // seconds. If nobody does anything for longer, the team waits for the reader, and that is cut out
const NAMES = { plan: "Planner", round: "Researcher", review: "Reviewer", judge: "Judge", write: "Writer", check: "Fact checker" };
const TICKS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];
const words = new Map(); // id of a span -> what was said, once somebody wanted to know

/** Get the recording of a run. Those made by an older version have none. */
export async function learnSteps(run) {
  run.steps = await api(`runs/${run.id}/trace`).catch(() => []);
}

/** The stretches of time that these spans cover, without those between them that are longer than `pause`. */
export function stretches(spans, pause = 0) {
  const found = [];
  for (const { start, end } of [...spans].sort((a, b) => a.start - b.start)) {
    const last = found.at(-1);
    if (last && start - last.to <= pause) last.to = Math.max(last.to, end);
    else found.push({ from: start, to: end });
  }
  return found;
}

export const busy = (spans) => stretches(spans).reduce((sum, { from, to }) => sum + to - from, 0);

/** A clock that only runs while somebody works: { total, at(time), cuts }, all in seconds. */
export function clock(spans) {
  const pieces = stretches(spans, PAUSE);
  let total = 0;
  for (const piece of pieces) {
    piece.at = total;
    total += piece.to - piece.from;
  }
  const at = (time) => {
    const piece = pieces.findLast(({ from }) => from <= time) ?? pieces[0];
    return piece.at + Math.min(time, piece.to) - piece.from;
  };
  return { total, at, cuts: pieces.slice(1).map((piece) => piece.at) };
}

/** Which row each span gets, so that those of the same time lie below each other. */
export function rowsOf(spans) {
  const free = []; // when each row is free again
  return spans.map(({ start, end }) => {
    let row = free.findIndex((time) => time <= start);
    if (row < 0) row = free.length;
    free[row] = end;
    return row;
  });
}

/** Who did something, in the order in which they began, and researchers by their numbers: [{ key, who, lane, spans }]. */
export function lanes(spans) {
  const found = new Map();
  for (const span of spans) {
    if (!span.who) continue;
    const key = `${span.who}${span.lane}`;
    if (!found.has(key)) found.set(key, { key, who: span.who, lane: span.lane, spans: [] });
    found.get(key).spans.push(span);
  }
  const list = [...found.values()], order = [...new Set(list.map(({ who }) => who))];
  return list.sort((a, b) => order.indexOf(a.who) - order.indexOf(b.who) || a.lane - b.lane);
}

const took = ({ start, end }) => seconds(end - start);
const seconds = (time) => (time < 10 ? `${time.toFixed(1)}\u00a0s` : duration(time));
/** A moment on the axis: "20 s", or "1:30" if the whole is longer than a minute. */
export const moment = (time, total) => (total < 60 ? `${time}\u00a0s` : `${Math.floor(time / 60)}:${String(time % 60).padStart(2, "0")}`);
const site = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };

const OPENS = { look_up_paper: "Looks up the paper", read_open_copy: "Looks for a free copy of", read_archived_copy: "Looks in the archive for" };

/** What a span was, in words. */
export function told(span) {
  const { kind, name, brief, input, output, error } = span;
  const what = kind === "search" ? `Searches ${name === "web_search" ? "the web" : "journal articles"} for “${brief}”`
    : kind === "page" ? `${OPENS[name] ?? "Opens"} ${site(brief)}`
      : brief ? `Says “${brief.toLowerCase()}” to one question` : `${name} reads ${plural(input ?? 0, "token")} and writes ${number(output ?? 0)}`;
  return `${what}, ${took(span)}${error ? `. ${error}` : ""}`;
}

/** The time in three shares, in words and as a bar: the models, the web, and the rest. */
export function shares(spans) {
  const { total } = clock(spans), calls = spans.filter(({ kind }) => kind === "model");
  const model = busy(calls), web = busy(spans.filter(({ kind }) => ["search", "page"].includes(kind)));
  const both = busy(spans.filter(({ kind }) => kind !== "step"));
  return { total, model, web: Math.max(0, both - model), rest: Math.max(0, total - both), alongside: Math.max(0, model + web - both),
    calls: calls.length, read: calls.reduce((sum, { input }) => sum + (input ?? 0), 0), written: calls.reduce((sum, { output }) => sum + (output ?? 0), 0) };
}

function open(run, view, span) {
  run.step = run.step === span.id ? "" : span.id;
  run.lost = "";
  view.draw();
  if (run.step && !words.has(span.id)) {
    api(`runs/${run.id}/trace/${span.id}`).then((found) => words.set(span.id, found), () => { run.lost = span.id; }).then(view.draw);
  }
}

const SPEAKERS = { system: "What it was told to do", human: "What it was given", ai: "What it had said before", tool: "What a tool brought" };

/** What was said in the step that is open. */
function detail(span, lost) {
  const said = words.get(span.id), text = (name, value, fold) => value && (fold
    ? el("details", { "data-key": `${span.id}-${name}` }, el("summary", {}, name), el("pre", { dir: "auto", tabindex: "0" }, value))
    : [el("h4", {}, name), el("pre", { dir: "auto", tabindex: "0" }, value)]);
  return el("div", { class: `step-detail by-${span.who}`, "data-key": `detail-${span.id}`, role: "region", "aria-label": "The step that you opened" },
    el("p", { class: "step-name" }, icon(span.kind === "model" ? "model" : span.kind === "search" ? "round" : "read"), el("strong", {}, told(span))),
    !said ? el("p", lost ? { class: "error", role: "alert" } : { class: "quiet-text" }, lost ? "These words could not be loaded. Close this step and open it again." : "One moment")
      : span.kind === "model" ? [
        (said.asked ?? []).map(({ role, text: value, thought }) => [text(SPEAKERS[role] ?? role, value, role === "system"),
          thought && text("A thought that was put into its mouth", thought, true)]),
        text("What it thought", said.thought, true), text("What it answered", said.said)]
        : [text(span.kind === "search" ? "What it looked for" : "Where", said.asked?.[0]?.text), text("What came back", said.said)]);
}

/** Arrow keys go from one step to the next, so that a keyboard needs one stop for the whole drawing. */
function walk(event) {
  const by = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: "down", ArrowUp: "up" }[event.key], here = event.target.closest(".bar");
  if (!by || !here || event.altKey || event.ctrlKey || event.metaKey) return;
  const all = [...event.currentTarget.querySelectorAll(".bar")], line = here.closest(".time-lane");
  let next;
  if (typeof by === "number") next = all[all.indexOf(here) + by];
  else {
    const side = by === "down" ? line.nextElementSibling : line.previousElementSibling, x = here.getBoundingClientRect().left;
    const far = (bar) => Math.abs(bar.getBoundingClientRect().left - x);
    next = side && [...side.querySelectorAll(".bar")].sort((a, b) => far(a) - far(b))[0];
  }
  event.preventDefault();
  if (!next) return;
  here.tabIndex = -1;
  next.tabIndex = 0;
  next.focus();
}

/** Whether there is something to draw: a recording with calls of a model, searches or pages. */
export const recorded = (run) => run.status !== "running" && Boolean(run.steps?.some(({ kind, end }) => end && kind !== "step"));

export function trace(run, view) {
  if (!recorded(run)) return null;
  const all = run.steps.filter(({ end }) => end), list = lanes(all);
  const { total, at, cuts } = clock(all), sum = shares(all);
  const step = TICKS.find((size) => total / size <= 7) ?? 7200, share = (time) => (at(time) / total).toFixed(4);
  const chosen = all.find(({ id }) => id === run.step), first = chosen ?? all.find(({ kind }) => kind !== "step");
  const several = list.filter(({ who }) => who === "round").length > 1;
  const bar = (row) => (span) => el("button", { type: "button", "data-key": span.id, tabindex: span === first ? "0" : "-1", title: told(span), "aria-label": told(span),
    class: ["bar", span.kind, span.error && "failed", span.brief && span.kind === "model" && (/^y/i.test(span.brief) ? "yes" : "no")].filter(Boolean).join(" "),
    "aria-expanded": String(span.id === run.step), vars: { "--from": share(span.start), "--to": share(span.end), "--row": row(span) }, onclick: () => open(run, view, span) });
  const lane = ({ key, who, lane: n, spans }) => {
    const calls = spans.filter(({ kind }) => kind === "model"), web = spans.filter(({ kind }) => ["search", "page"].includes(kind));
    const own = rowsOf(calls), rows = rowsOf(web), deep = calls.length ? Math.max(...own) + 1 : 0;
    return el("li", { class: `time-lane by-${who}`, "data-key": key, vars: { "--calls": deep, "--web": web.length ? Math.max(...rows) + 1 : 0 } },
      el("p", { class: "time-name" }, sign(who, "done", who === "round" && several ? n : null), el("span", {}, `${NAMES[who]}${who === "round" && several ? ` ${n}` : ""}`)),
      el("div", { class: "time-bars" },
        spans.filter(({ kind }) => kind === "step").map((span) => el("i", { class: "band", "data-key": span.id, vars: { "--from": share(span.start), "--to": share(span.end) } })),
        calls.map((span, i) => bar(() => own[i])(span)), web.map((span, i) => bar(() => rows[i])(span))));
  };
  const part = (name, time, label) => time / total > 0.005 && el("span", { class: name, vars: { "--n": time.toFixed(2) } },
    el("b", {}, label), " ", seconds(time));
  return [
    el("h2", {}, "Every step, on a time line"),
    el("p", {}, `${duration(total, true)} of work: ${plural(sum.calls, "call")} of a model, which read ${number(sum.read)} tokens and wrote ${number(sum.written)}. `,
      "Open a step to read the very words that went to the model and came back."),
    el("p", { class: "time-shares", "data-key": "shares" }, part("by-model", sum.model, "The model"), part("by-web", sum.web, "The web"), part("by-app", sum.rest, "The app itself")),
    el("div", { class: "timeline", "data-key": "timeline", role: "group", "aria-label": "Steps on a time line. Use the arrow keys to go from one to the next", onkeydown: walk },
      el("p", { class: "time-axis", "aria-hidden": "true" }, Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => el("span", { vars: { "--from": ((i * step) / total).toFixed(4) } }, moment(i * step, total))),
        cuts.map((cut) => el("i", { title: "The team waited here", vars: { "--from": (cut / total).toFixed(4) } }))),
      el("ol", {}, list.map(lane))),
    el("p", { class: "key" }, el("span", {}, el("i", { class: "call" }), "a call of the model"), all.some(({ kind, brief }) => kind === "model" && brief) && [el("span", {}, el("i", { class: "yes" }), "“yes” to a sentence"), el("span", {}, el("i", { class: "no" }), "“no”")],
      el("span", {}, el("i", { class: "web" }), "a search or a page"), all.some(({ error }) => error) && el("span", {}, el("i", { class: "failed" }), "did not work")),
    chosen && detail(chosen, run.lost === chosen.id),
  ];
}
