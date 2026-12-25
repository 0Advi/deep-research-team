/** The report: text on the left, and in the margin where each part comes from. */

import { post } from "../api.js";
import { act, el } from "../dom.js";
import { plural, when } from "../format.js";
import { icon, sign } from "../icons.js";
import { start } from "../runs.js";
import { changed } from "./again.js";
import { disputes } from "./disputes.js";
import { note, origin, sourceList } from "./evidence.js";
import { blocks, write } from "./markdown.js";

/** Markdown as rows of text and margin.
 *
 *  `scope` names the text, so that a note opened in one text stays out of the others. `doubts` are
 *  marked in the text, with the fact checker's reason beside them. */
export function prose(run, view, scope, text, { doubts = [], from = 0, className = "" } = {}) {
  const ids = new Map(doubts.map((doubt, i) => [doubt.statement, `${scope}-doubt-${i}`]));

  function row(key, tag, content, props = {}) {
    const cited = new Set();
    const cite = (n, statement) => {
      cited.add(n);
      const open = view.note?.scope === scope && view.note.row === key && view.note.n === n;
      return el("button", { type: "button", class: "cite", "data-kin": `source-${n}`, "aria-label": `Source ${n}, show the quotes`,
        "aria-expanded": String(open), "aria-controls": open && "note",
        onclick: () => view.toggleNote({ scope, row: key, n, statement }) }, n);
    };
    const cell = Array.isArray(content) ? table(content, cite)
      : write(el(tag, { dir: "auto", ...props }), content, cite, ids);
    const marks = [...cell.querySelectorAll(".doubt")];
    const objections = doubts.map((doubt, i) => ({ ...doubt, kin: `${scope}-doubt-${i}` }))
      .filter(({ kin }) => marks.some((mark) => mark.id === kin));
    const open = view.note?.scope === scope && view.note.row === key;
    return el("div", { class: `row ${className}`, "data-key": key },
      cell,
      open && note(run, view.note, () => view.toggleNote(null)),
      el("div", { class: "side" },
        objections.length > 0 && el("div", { class: "reasons" },
          objections.map(({ reason, kin }) => el("p", { class: "objection", "data-kin": kin }, reason))),
        // The same as the citations in the text, for the eye and the mouse. Keyboards and screen
        // readers already have those, so these stay out of their way.
        el("ul", { class: "refs", "aria-hidden": "true" }, [...cited].sort((a, b) => a - b).map((n) => {
          const source = run.sources.find((s) => s.n === n);
          return source && el("li", {}, el("button", { type: "button", tabindex: "-1", "data-kin": `source-${n}`,
            onclick: () => view.toggleNote({ scope, row: key, n, statement: content.toString() }) },
          el("b", { class: "num" }, n), el("span", {}, origin(source))));
        }))));
  }

  const list = (key, { tag, start, items }) => el(tag,
    { class: className || null, "data-key": key, start: tag === "ol" && start },
    items.map((item, i) => el("li", { "data-key": `${key}.${i}` },
      row(`${key}.${i}`, "div", item.text),
      item.list && list(`${key}.${i}l`, item.list))));

  return blocks(text).map((block, i) => {
    const key = `${scope}-${i}`;
    if (i < from) return null;
    if (block.tag === "hr") return el("hr", { class: className || null, "data-key": key });
    if (block.items) return list(key, block);
    if (block.rows) return row(key, "table", block.rows);
    if (block.tag === "pre") return el("pre", { class: className || null, tabindex: "0", "data-key": key }, block.text);
    return row(key, block.tag, block.text, /^h/.test(block.tag) ? { id: key, tabindex: "-1" } : {});
  });
}

// Tables and code scroll sideways if they are wider than the text, so the keyboard must be able to reach them.
const table = ([head, ...rows], cite) => el("div",
  { class: "table", role: "group", "aria-label": "Table", tabindex: "0" },
  el("table", {},
    el("thead", {}, el("tr", {}, head.map((cell) => write(el("th", { scope: "col" }), cell, cite)))),
    el("tbody", {}, rows.map((cells) => el("tr", {}, cells.map((cell) => write(el("td"), cell, cite)))))));

/** The headings of the report, as [{ id, text, deep }]. */
export const headings = (run) => blocks(run.report ?? "").flatMap((block, i) =>
  (/^h/.test(block.tag) ? [{ id: `text-${i}`, text: block.text, deep: block.tag === "h3" }] : []));

/** In which parts of the report each source is cited: source number -> headings. */
export function citedIn(run) {
  const found = new Map();
  let part = null;
  const look = (content, i) => {
    if (/^h/.test(content.tag)) part = { id: `text-${i}`, text: content.text };
    const words = [content.text, content.rows].flat(2).join(" ");
    for (const [, numbers] of words.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
      for (const n of numbers.split(",").map(Number)) {
        if (!found.has(n)) found.set(n, new Set());
        if (part) found.get(n).add(part);
      }
    }
    for (const item of content.items ?? content.list?.items ?? []) look(item);
  };
  blocks(run.report ?? "").forEach(look);
  return found;
}

/** An objection of the fact checker, which arrives as `"statement": reason`. */
export function objection(problem) {
  const [, statement, reason] = problem.match(/^"(.*)": (.*)$/s) ?? [null, problem, ""];
  return { statement, reason };
}

export function report(run, view) {
  if (run.report !== null) {
    const rows = el("div", { class: "prose", "data-key": "prose" },
      prose(run, view, "text", run.report, { doubts: run.doubts }));
    return [
      run.options.depth === "quick" && quickly(run),
      changed(run),
      run.warnings.length > 0 && el("div", { class: "warnings" }, icon("alert"),
        el("p", {}, `Read with care. ${run.warnings.join(". ")}.`)),
      doubtList(run, "text", run.doubts, rows),
      rows,
      run.disagreements.length > 0 && el("section", { id: "disputes", tabindex: "-1", "data-key": "disputes" },
        el("h2", {}, "Where sources disagree"), disputes(run.disagreements, run.sources)),
      run.sources.length > 0 && el("section", { id: "sources", tabindex: "-1", "data-key": "sources" },
        el("h2", {}, "Sources"),
        run.independent < run.sources.length && run.independent > 0 && el("p", { class: "quiet-text" },
          `These ${run.sources.length} sources count as ${run.independent}, because some have the same text or publisher.`),
        recheck(run, view),
        sourceList(run, citedIn(run))),
    ];
  }
  if (!run.text && !run.before) return null;
  const [sentBack] = run.drafts.filter((draft) => draft.problems).slice(-1);
  const marks = { doubts: (sentBack?.problems ?? []).map(objection) };
  // A new draft goes over the old one from the top, so the page keeps its length while you read.
  const written = blocks(run.text).length;
  const { problems, count } = run.drafts.at(-1) ?? {}, reading = count > 0 && !problems;
  return [
    el("div", { class: "going", "data-key": "going" },
      sign(reading ? "check" : "write", run.status === "running" ? "live" : "paused"), el("p", {}, state(run))),
    el("div", { class: `prose draft${run.status === "running" && !problems && !reading ? " writing" : ""}`, "data-key": "prose" },
      prose(run, view, "text", run.text, run.drafts.at(-1)?.problems ? marks : {}),
      run.before && prose(run, view, "text", run.before, { ...marks, from: written, className: "old" })),
  ];
}

/** A way to find out whether the quotes are still on their pages. */
function recheck(run, view) {
  const pages = run.sources.filter(({ url, link, evidence }) => (link || /^https?:/.test(url)) && evidence.some(({ preview }) => !preview));
  if (!pages.length) return null;
  const error = el("p", { class: "error", role: "alert" }), at = run.checkedAgain?.at;
  return el("div", { class: "recheck", "data-key": "recheck" },
    el("button", { type: "button", class: "quiet", onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
      const { sources } = await post(`runs/${run.id}/recheck`);
      run.checkedAgain = { sources, at: Date.now() }; // the stream of a run that rests is closed
      view.draw();
    }) }, icon("again"), "Check the quotes again"),
    el("span", { class: "quiet-text" }, at ? `Last checked ${lower(when(at))}`
      : `Opens ${plural(pages.length, "page")} and looks for them. Takes up to a minute`),
    error);
}

const lower = (text) => text[0].toLowerCase() + text.slice(1);

/** What a quick look leaves out, and the way to real research. */
function quickly(run) {
  const error = el("p", { class: "error", role: "alert" });
  return el("div", { class: "going quick", "data-key": "quick" },
    el("p", {}, "This was a quick look: one researcher, and nobody reviewed the evidence."),
    el("button", { type: "button", onclick: ({ currentTarget }) => act(currentTarget, error, () =>
      start({ ...run.options, question: run.question, depth: "normal", auto_approve: true })) }, icon("round"), "Research it in full"),
    error);
}

function state(run) {
  const draft = run.drafts.at(-1);
  if (draft?.problems) {
    return `The fact checker sent this draft back with ${plural(draft.problems.length, "objection")}. `
      + "The writer is correcting it.";
  }
  if (draft?.count) {
    return `This is a draft. The fact checker is comparing ${plural(draft.count, "statement")} with the quotes they cite.`;
  }
  if (run.before) return "The writer is going over the draft again. Nothing here is checked yet.";
  return "This is a draft. Nothing in it is checked yet.";
}

/** The statements to double-check, each with a way to its place in `rows`. With `onlyLost`, just those
 *  that could not be marked in the text. */
export function doubtList(run, scope, doubts, rows, onlyLost = false) {
  const list = doubts.map((doubt, i) => ({ ...doubt, kin: `${scope}-doubt-${i}`, place: rows.querySelector(`#${scope}-doubt-${i}`) }))
    .filter(({ place }) => !onlyLost || !place);
  return list.length > 0 && el("details",
    { class: "doubts", open: matchMedia("(min-width: 48em)").matches, "data-key": `${scope}-doubts` },
    el("summary", {}, `Double-check ${plural(list.length, "statement")}`),
    el("ul", {}, list.map(({ statement, reason, place, kin }) => el("li", { "data-kin": kin },
      el("p", { class: "statement", dir: "auto" }, statement),
      el("p", {}, el("span", { class: "objection" }, reason), " ",
        place && el("a", { href: `#${run.id}/${place.id}` }, "Show it in the text"))))));
}
