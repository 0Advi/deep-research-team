/** What is known so far, while the team is still at work: what was found, instead of what was done. */

import { el } from "../dom.js";
import { plural } from "../format.js";
import { sign } from "../icons.js";
import { heading, quote } from "./evidence.js";
import { thrownOut } from "./state.js";

/** The sources of the researchers in the order in which they came back, each of them once: [{ url, title, ...,
 *  quotes: [{ quote, by, sure }] }]. `by` are those who brought a quote. Sentences that only look good so far, while
 *  somebody still weighs others, come at the end and are not `sure`. */
export function known(run) {
  const sources = new Map();
  const add = (id, item, sure) => {
    if (!sources.has(item.url)) sources.set(item.url, { ...item, quotes: new Map() });
    const { quotes } = sources.get(item.url);
    if (!quotes.has(item.quote)) quotes.set(item.quote, { quote: item.quote, by: [], sure });
    if (!quotes.get(item.quote).by.includes(id)) quotes.get(item.quote).by.push(id);
  };
  const lanes = Object.entries(run.lanes);
  const good = lanes.flatMap(([id, lane]) => (lane.findings ?? []).map((finding) => ({ id, finding, back: lane.back })))
    .filter(({ finding }) => !thrownOut(run, finding)).sort((a, b) => a.back - b.back);
  for (const { id, finding } of good) add(id, finding, true);
  // The reviewer sets aside what a second researcher brings of the same page. For the reader, both have found it.
  for (const [id, lane] of lanes) {
    for (const f of lane.findings ?? []) if (sources.get(f.url)?.quotes.has(f.quote)) add(id, f, true);
  }
  for (const [id, lane] of lanes) for (const hint of lane.hints) add(id, hint, false);
  return [...sources.values()].map((source) => ({ ...source, quotes: [...source.quotes.values()] }));
}

/** The list of them, or nothing as long as there is nothing. */
export function knownList(run) {
  const sources = known(run), quotes = sources.flatMap((source) => source.quotes), sure = quotes.filter((item) => item.sure).length;
  if (!quotes.length) return null;
  const several = Object.keys(run.lanes).length > 1, reviewed = run.rounds.at(-1)?.review;
  return el("section", { class: "known-so-far", "data-key": "known" },
    el("h2", {}, "What is known so far"),
    el("p", { class: "quiet-text" }, !sure ? "The model finds that these sentences help. It is still weighing others."
      : [`${plural(sure, "quote")} from ${plural(sources.filter((source) => source.quotes.some((item) => item.sure)).length, "source")}. `,
        reviewed ? "The reviewer has looked at them." : several && "The reviewer has not looked at them yet."]),
    el("ol", {}, sources.map((source) => el("li", { "data-key": source.url },
      source.quotes.map(({ quote: text, by, sure: found }) => el("div", { class: found ? null : "hint", "data-key": text },
        found ? quote(text) : el("blockquote", { dir: "auto" }, text),
        several && el("span", { class: "found-by" }, by.map((id) => sign("round", "done", id)), el("span", { class: "sr" }, `Found by researcher ${by.join(" and ")}`)))),
      heading({ ...source, n: null })))));
}
