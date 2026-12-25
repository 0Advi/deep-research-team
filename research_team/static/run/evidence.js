/** The proof behind the text: sources, quotes, and the note that a citation opens. */

import { el } from "../dom.js";
import { thrownOut } from "./state.js";

const isWeb = (url) => /^https?:\/\//.test(url);

/** Where a source is from, in a few words: the site, the journal, or the reader's own file. */
export function origin({ url, title }) {
  if (!isWeb(url)) return title;
  const journal = /^https?:\/\/(dx\.)?doi\.org\//.test(url) && title.match(/\(([^()]*\d{4})\)$/);
  if (journal) return journal[1];
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return title; }
}

const sourceLink = ({ url, title }) => (isWeb(url)
  ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", dir: "auto" }, title || url)
  : el("span", { dir: "auto" }, title));

/** Words that really are in a source. Nothing else in the app is highlighted. */
const quote = (text) => el("blockquote", { dir: "auto" }, el("mark", {}, text));

const words = (text) => new Set(text.toLowerCase().match(/[\p{L}\p{N}]{3,}/gu));

/** The quotes that share most words with the statement come first. */
function closest(statement, evidence) {
  const wanted = words(statement);
  const shared = ({ claim, quote }) => [...words(`${claim} ${quote}`)].filter((w) => wanted.has(w)).length;
  return evidence.map((item) => [shared(item), item]).sort((a, b) => b[0] - a[0]).map(([, item]) => item);
}

/** Who found a quote, and how. */
function provenance(run, url, text) {
  for (const [id, lane] of Object.entries(run.lanes)) {
    const found = lane.findings?.find((f) => f.url === url && f.quote === text);
    if (found) {
      return el("p", {}, "Found by ", el("a", { href: `#${run.id}/q${id}` }, `researcher ${id}`),
        found.preview && ", in a search preview. The page was not read in full");
    }
  }
  return null;
}

/** The note beside a statement: what the cited source says, word for word. */
export function note(run, { n, statement }, close) {
  const source = run.sources.find((s) => s.n === n);
  if (!source) return null;
  return el("div", { class: "note-card", id: "note", role: "group", "aria-label": `Quotes from source ${n}` },
    el("p", { class: "note-source" }, el("b", {}, n), " ", sourceLink(source)),
    isWeb(source.url) && el("p", {}, origin(source)),
    closest(statement, source.evidence).map((item) => [
      quote(item.quote), provenance(run, source.url, item.quote)]),
    el("button", { type: "button", class: "quiet", onclick: close }, "Close"));
}

/** The numbered list at the end of a report, with every quote used. */
export const sourceList = (sources) => el("ol", { class: "sources" }, sources.map((source) =>
  el("li", { "data-key": `source-${source.n}` },
    el("div", { class: "row" },
      el("div", {}, el("b", {}, source.n), " ", sourceLink(source)),
      el("p", { class: "side" }, isWeb(source.url) ? origin(source) : "Your document")),
    el("details", {},
      el("summary", {}, source.evidence.length === 1 ? "1 quote used" : `${source.evidence.length} quotes used`),
      source.evidence.map((item) => quote(item.quote))))));

/** One thing a researcher found: the claim, the quote, and why it was thrown out if it was. */
export function finding(run, f) {
  const out = thrownOut(run, f);
  return el("li", { class: `row finding${out ? " out" : ""}`, "data-key": f.id },
    el("div", {},
      f.claim !== f.quote && el("p", { dir: "auto" }, f.claim),
      out ? el("blockquote", { dir: "auto" }, el("s", {}, f.quote)) : quote(f.quote)),
    el("div", { class: "side" },
      out && el("p", { class: "objection" }, `Thrown out. ${out}`),
      f.url && el("p", {}, sourceLink(f)),
      f.url && isWeb(f.url) && el("p", {}, origin(f)),
      f.preview && el("p", {}, "From a search result or abstract. The full text was not read"),
      f.confidence === "low" && !out && el("p", {}, "The researcher was not sure about this one")));
}
