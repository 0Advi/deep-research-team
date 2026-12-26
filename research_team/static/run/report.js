/** The report: text on the left, and in the margin where each part comes from. */

import { post } from "../api.js";
import { act, el, textOf } from "../dom.js";
import { duration, plural, when } from "../format.js";
import { icon, sign } from "../icons.js";
import { begins } from "./ask.js";
import { disputes } from "./disputes.js";
import { note, origin, sourceList } from "./evidence.js";
import { outlook } from "./forecast.js";
import { glance } from "./glance.js";
import { blocks, write } from "./markdown.js";
import { checking } from "./state.js";
import { chosen, fits, open, table as matrix, views } from "./table.js";

/** Whether two notes belong to one citation: the one at this place in a row of a text. */
export const sameNote = (a, b) => Boolean(a && b) && ["scope", "row", "at"].every((key) => a[key] === b[key]);

/** Markdown as rows of text and margin.
 *
 *  `scope` names the text, so that a note opened in one text stays out of the others. `doubts` are
 *  marked in the text, with the fact checker's reason beside them, and statements that have `passed` are inked.
 *  `sources` are those that the citations of this text point to. */
export function prose(run, view, scope, text, { doubts = [], passed, sources = run.sources, from = 0, className = "" } = {}) {
  const ids = new Map(doubts.map((doubt, i) => [doubt.statement, `${scope}-doubt-${i}`]));
  const reasons = new Map(doubts.map(({ statement, reason }) => [statement, reason]));

  function row(key, tag, content, props = {}) {
    const cited = new Map(); // number of a source -> the note of its first citation here
    let count = 0, shown = null;
    const cite = (n, statement, clause) => {
      const mine = { scope, row: key, at: count, n, statement, clause, why: reasons.get(statement), sources }, open = sameNote(view.note, mine);
      count += 1;
      if (open) shown = mine;
      if (!cited.has(n)) cited.set(n, mine);
      return el("button", { type: "button", class: "cite", "data-kin": `source-${n}`, "aria-label": `Source ${n}, show the quotes`,
        "aria-expanded": String(open), "aria-controls": open && "note",
        // The keyboard presses without a click, and then it wants to go on inside the note.
        onclick: ({ detail } = {}, walk = "") => view.toggleNote(mine, { walk, keys: detail === 0 }) }, n);
    };
    const cell = Array.isArray(content) ? cells(content, cite)
      : write(el(tag, { dir: "auto", ...props }), content, cite, { doubts: ids, passed });
    const marks = [...cell.querySelectorAll(".doubt")];
    const objections = doubts.map((doubt, i) => ({ ...doubt, kin: `${scope}-doubt-${i}` }))
      .filter(({ kin, reason }) => reason && marks.some((mark) => mark.id === kin));
    return el("div", { class: `row ${className}`, "data-key": key },
      cell,
      shown && !view.wide && note(run, shown, view),
      el("div", { class: "side", "data-key": "side" },
        objections.length > 0 && el("div", { class: "reasons" },
          objections.map(({ reason, kin }) => el("p", { class: "objection", "data-kin": kin }, reason))),
        run.status === "done" && asked(run, cell),
        // The same as the citations in the text, for the eye and the mouse. Keyboards and screen
        // readers already have those, so these stay out of their way.
        el("ul", { class: "refs", "aria-hidden": "true" }, [...cited].sort(([a], [b]) => a - b).map(([n, first]) => {
          const source = sources.find((s) => s.n === n);
          return source && el("li", {}, el("button", { type: "button", tabindex: "-1", "data-kin": `source-${n}`,
            onclick: () => view.toggleNote(first) }, el("b", { class: "num" }, n), el("span", {}, origin(source))));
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

/** What was asked about words that begin in this part of a text. It leads to the answer. */
function asked(run, cell) {
  const here = ({ about }) => about && begins(textOf(cell), about);
  return [run.answers.map((answer, i) => here(answer) && el("a", { class: "asked-here", href: `#${run.id}/answer-${i}`, "data-key": `asked-${i}` },
    icon("ask"), el("span", { dir: "auto" }, answer.question))),
  run.asking && here(run.asking) && el("p", { class: "asked-here", "data-key": "asking" }, icon("ask"),
    el("span", {}, "Answering, ", el("time", { "data-since": run.asking.since }, duration(0))))];
}

// Tables and code scroll sideways if they are wider than the text, so the keyboard must be able to reach them.
const cells = ([head, ...rows], cite) => el("div",
  { class: "table", role: "group", "aria-label": "Table", tabindex: "0" },
  el("table", {},
    el("thead", {}, el("tr", {}, head.map((cell) => write(el("th", { scope: "col" }), cell, cite)))),
    el("tbody", {}, rows.map((row) => el("tr", {}, row.map((cell) => write(el("td"), cell, cite)))))));

/** The headings of the report, as [{ id, text, deep }]. */
export const headings = (run) => blocks(run.report ?? "").flatMap((block, i) =>
  (/^h/.test(block.tag) ? [{ id: `text-${i}`, text: block.text, deep: block.tag === "h3" }] : []));

/** How often and in which parts of the report each source is cited: source number -> { times, parts }. */
export function citedIn(run) {
  const found = new Map();
  let part = null;
  const look = (content, i) => {
    if (/^h/.test(content.tag)) part = { id: `text-${i}`, text: content.text };
    const words = [content.text, content.rows].flat(2).join(" ");
    for (const [, numbers] of words.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
      for (const n of numbers.split(",").map(Number)) {
        if (!found.has(n)) found.set(n, { times: 0, parts: new Set() });
        found.get(n).times += 1;
        if (part) found.get(n).parts.add(part);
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
    const rows = prose(run, view, "text", run.report, { doubts: run.doubts }), cited = citedIn(run);
    const lost = unmarked("text", run.doubts, rows);
    // The answer comes first, and then what it rests on. Everything else follows.
    const second = blocks(run.report).findIndex(({ tag }, i) => i > 0 && tag === "h2");
    rows.splice(second < 0 ? rows.length : second, 0, [glance(run, view, cited, lost.length), doubtList(lost)]);
    return [
      run.warnings.length > 0 && el("div", { class: "warnings" }, icon("alert"),
        el("p", {}, `Read with care. ${run.warnings.join(". ")}.`)),
      el("div", { class: "prose", "data-key": "prose" }, rows),
      run.disagreements.length > 0 && el("section", { id: "disputes", tabindex: "-1", "data-key": "disputes" },
        el("h2", {}, "Where sources disagree"), disputes(run.disagreements, run.sources)),
      run.sources.length > 0 && el("section", { id: "sources", tabindex: "-1", "data-key": "sources" },
        el("div", { class: "head" }, el("h2", {}, "Sources"), fits(run) && views(view)),
        run.independent < run.sources.length && run.independent > 0 && el("p", { class: "quiet-text" },
          `These ${run.sources.length} sources count as ${run.independent}, because some have the same text or publisher.`),
        recheck(run, view),
        fits(run) && chosen() ? [matrix(run, cited), sourceList(run, cited, true)] : sourceList(run, cited), open(run)),
    ];
  }
  if (!run.text && !run.before) return null;
  const [sentBack] = run.drafts.filter((draft) => draft.problems).slice(-1);
  const marks = { doubts: (sentBack?.problems ?? []).map(objection) };
  // A new draft goes over the old one from the top, so the page keeps its length while you read.
  const written = blocks(run.text).length;
  const { problems, count } = run.drafts.at(-1) ?? {}, reading = count > 0 && !problems;
  // What the fact checker has been through is inked, or underlined in red.
  const told = [...run.verdicts.values()], fared = {
    passed: new Set(told.filter(({ passed }) => passed).map(({ statement }) => statement)),
    doubts: told.filter(({ passed }) => !passed).map(({ statement }) => ({ statement, reason: "" })) };
  return [
    el("div", { class: "going", "data-key": "going" },
      sign(reading ? "check" : "write", run.status === "running" ? "live" : "paused"),
      el("div", {}, el("p", {}, state(run)), reading ? fate(run) : outlook(run, false))),
    el("div", { class: `prose draft${run.status === "running" && !problems && !reading ? " writing" : ""}`, "data-key": "prose" },
      prose(run, view, "text", run.text, problems ? marks : fared),
      run.before && prose(run, view, "text", run.before, { ...marks, from: written, className: "old" })),
  ];
}

/** A piece for each statement of a draft: which have passed, which not, and which are still to come. */
function fate(run) {
  return el("p", { class: "fate", "aria-hidden": "true" }, Array.from({ length: checking(run).count }, (_, i) => {
    const verdict = run.verdicts.get(i);
    return el("i", { class: verdict && (verdict.passed ? "ok" : "bad") });
  }));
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

function state(run) {
  const draft = run.drafts.at(-1), { count, passed, doubted } = checking(run);
  if (draft?.problems) {
    return `The fact checker sent this draft back with ${plural(draft.problems.length, "objection")}. `
      + "The writer is correcting it.";
  }
  if (run.repaired) return "The statements that did not match their quotes were put right. The report is almost ready.";
  if (count && passed + doubted >= count && doubted) {
    return `${plural(doubted, "statement")} ${doubted === 1 ? "says" : "say"} something else than the quotes. `
      + `The fact checker is putting ${doubted === 1 ? "it" : "them"} right.`;
  }
  if (passed + doubted) return `The fact checker is at statement ${Math.min(passed + doubted + 1, count)} of ${count}. What has passed is inked.`;
  if (count) return `This is a draft. The fact checker is comparing ${plural(count, "statement")} with the quotes they cite.`;
  if (run.before) return "The writer is going over the draft again. Nothing here is checked yet.";
  return "This is a draft. Nothing in it is checked yet.";
}

/** The doubted statements that could not be marked in the rows of a text, because it words them differently. */
export const unmarked = (scope, doubts, rows) => doubts.filter((_, i) =>
  !rows.flat(9).some((row) => row?.querySelector(`#${scope}-doubt-${i}`)));

/** These, below the text. */
export const doubtList = (doubts) => doubts.length > 0 && el("details", { class: "doubts", open: true, "data-key": "doubts" },
  el("summary", {}, `Double-check ${plural(doubts.length, "statement")}`),
  el("ul", {}, doubts.map(({ statement, reason }) => el("li", {},
    el("p", { class: "statement", dir: "auto" }, statement), el("p", { class: "objection" }, reason)))));
