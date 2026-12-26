/** The page behind a citation, as the team has read it, beside the report: with the quote marked in its place, and
 *  every other quote of this source a little lighter. It is the note of the citation in large, so the arrows go on
 *  from citation to citation here, too. */

import { api } from "../api.js";
import { $, el, patch } from "../dom.js";
import { published } from "../format.js";
import { icon } from "../icons.js";
import { closest, heading, passage, quote } from "./evidence.js";

const WORD = /[\p{L}\p{N}]+/gu;
const pages = new Map(); // run id and number of the source -> its page, or null if that is gone
let last = { key: "", node: null }; // the text on the page, which may be long and is not made anew for every drawing

/** Find out which sources can be read here: pages that were kept, and the reader's own files. */
export async function learn(run) {
  run.kept = new Set(await api(`runs/${run.id}/pages`).catch(() => []));
}

export const canRead = (run, n) => Boolean(run.kept?.has(n));

/** Where the quotes stand in a page, by their words, because spaces and signs may be others. Returns its paragraphs
 *  as [{ text, parts: [{ from, to, quotes }] }], where `quotes` are the places in the list of those that go over a part. */
export function markUp(text, quotes) {
  const lines = text.replace(/^Published: .*\n/, "").split(/\n+/).map((line) => line.trim()).filter(Boolean);
  const tokens = [], starts = new Map(); // place in `all` -> number of the word that begins there
  let all = " ";
  lines.forEach((line, i) => {
    for (const { 0: word, index } of line.matchAll(WORD)) {
      starts.set(all.length - 1, tokens.length);
      tokens.push({ line: i, from: index, to: index + word.length });
      all += `${word.toLowerCase()} `;
    }
  });
  const find = (words, after = 0) => starts.get(all.indexOf(` ${words.join(" ")} `, after)) ?? -1;
  const ranges = quotes.map((text) => {
    const words = text.toLowerCase().match(WORD) ?? [];
    let first = words.length ? find(words) : -1, end = first + words.length - 1;
    if (first < 0 && words.length > 8) { // a few words in it may be others, so its two ends have to do
      first = find(words.slice(0, 4));
      end = first < 0 ? -1 : find(words.slice(-4), all.indexOf(` ${words.slice(0, 4).join(" ")} `)) + 3;
      if (end < first || end - first > words.length * 1.3) first = -1;
    }
    return first < 0 ? null : { first, end };
  });
  const parts = lines.map((text) => ({ text, spots: [] }));
  ranges.forEach((range, quote) => {
    for (let i = range?.first ?? 1; i <= (range?.end ?? 0); i += 1) {
      const { line, from, to } = tokens[i], { spots } = parts[line], known = spots.findLast((spot) => spot.quote === quote);
      if (known) known.to = to; // up to the next word, with the space in front of it
      else spots.push({ quote, from, to });
    }
  });
  return parts.map(({ text, spots }) => {
    for (const spot of spots) spot.to += text.slice(spot.to).match(/^(?:\s?[%°€$£])?[^\p{L}\p{N}\s]*/u)[0].length; // the full stop belongs to it
    const cuts = [...new Set([0, text.length, ...spots.flatMap(({ from, to }) => [from, to])])].sort((a, b) => a - b);
    return { text, parts: cuts.slice(1).map((to, i) => ({ from: cuts[i], to,
      quotes: spots.filter((spot) => spot.from < to && spot.to > cuts[i]).map((spot) => spot.quote) })) };
  });
}

/** A page as nodes. `quotes[0]` is the one that it is about. */
function text(page, quotes) {
  const lines = markUp(page.text, quotes), found = lines.some(({ parts }) => parts.some((part) => part.quotes.includes(0)));
  const mark = ({ quotes: on }, words) => (!on.length ? words : el("mark", { class: on.includes(0) ? "this" : null }, words));
  return el("div", { class: "page", tabindex: "0", role: "region", "aria-label": "The page as the team has read it" },
    page.read_at && el("p", { class: "fine" }, `As the team has read it on ${published(page.read_at.slice(0, 10))}.`),
    !found && [quote(quotes[0]), el("p", { class: "fine" }, "These words are not found in the text below, most likely because it is laid out in another way.")],
    lines.map((line) => el(/^#{1,6} /.test(line.text) ? "h3" : "p", { dir: "auto" },
      line.parts.map((part) => mark(part, line.text.slice(part.from, part.to).replace(/^#{1,6} /, ""))))));
}

/** What the panel shows for the open citation. */
function panel(run, view) {
  const { n, statement, clause, why, sources } = view.note, source = sources.find((s) => s.n === n), id = `${run.id}/${n}`;
  const [best, ...more] = closest(source.evidence, clause, statement), open = passage(source, best), page = pages.get(id);
  if (page === undefined) {
    pages.set(id, null);
    api(`runs/${run.id}/pages/${n}`).catch(() => ({ gone: true })).then((found) => { pages.set(id, found); view.draw(); });
  }
  const key = `${id} ${best.id} ${Boolean(page)}`;
  if (last.key !== key) {
    const node = !page ? el("p", { class: "page fine" }, "Fetching the page") : page.gone
      ? el("div", { class: "page" }, quote(best.quote, best), el("p", { class: "fine" }, "The whole page was not kept."))
      : text(page, [best, ...more].map((item) => item.quote));
    last = { key, node, fresh: true };
  }
  const step = (name, label, by) => el("button", { type: "button", class: "quiet", id: name, "aria-label": label, onclick: () => view.step(by) }, icon(by < 0 ? "back" : "next"));
  return [
    el("header", {}, heading(source), el("button", { type: "button", class: "quiet close", onclick: () => view.toggleNote(null) }, icon("cross"), "Close")),
    why && el("p", { class: "why", "data-key": "why" }, icon("alert"), el("span", { dir: "auto" }, why)),
    el("div", { class: "turn", "data-key": "turn" }, step("note-back", "The citation before", -1), el("span", { id: "note-where" }), step("note-next", "The next citation", 1),
      open && el("a", { class: "open-at", href: open, target: "_blank", rel: "noopener noreferrer" }, icon("web"), "On the web")),
    last.node,
  ];
}

/** Draw the panel if a citation is being read in its page, or put it away. */
export function drawReader(run, view) {
  const open = Boolean(run && view.wide && view.note);
  $("reader").hidden = !open;
  $("run").classList.toggle("reads", open);
  if (!open) {
    patch($("reader"));
    last = { key: "", node: null };
    return;
  }
  patch($("reader"), panel(run, view));
  if (!last.fresh) return;
  last.fresh = false;
  const here = last.node.querySelector(".this");
  last.node.scrollTop = here ? here.offsetTop - last.node.clientHeight / 3 : 0;
}
