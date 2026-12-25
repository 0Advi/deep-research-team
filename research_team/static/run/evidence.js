/** The proof behind the text: sources, quotes, and the note that a citation opens. */

import { el } from "../dom.js";
import { published } from "../format.js";
import { icon, sign } from "../icons.js";
import { LEFT_OUT, thrownOut } from "./state.js";

const isWeb = (url) => /^https?:\/\//.test(url);
const KINDS = {
  paper: "Research paper",
  official: "Government or public body",
  university: "University",
  press_release: "Press release",
  community: "Anyone can post there",
};
const WEAK = ["press_release", "community"]; // kinds that prove little

/** Where a source can be opened: a page that was kept with the documents still has its address. */
const address = ({ url, link }) => link || url;

/** Where a source is from, in a few words: the site, the journal, or the reader's own file. */
export function origin(source) {
  const url = address(source), { title } = source;
  if (!isWeb(url)) return title;
  const journal = /^https?:\/\/(dx\.)?doi\.org\//.test(url) && title.match(/\(([^()]*\d{4})\)$/);
  if (journal) return journal[1];
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return title; }
}

/** The same, for places that show the title as well. */
export const place = (source) => (isWeb(address(source)) ? origin(source) : "Your document");

/** The lines about a source: where it is from, what it is, and whether it stands alone. */
export function about({ url, link, copy, title, kind, date, same_as, why }) {
  const from = place({ url, link, title });
  const dated = date && !from.includes(date.slice(0, 4)); // a journal comes with its year
  return el("p", { class: "about" },
    el("span", { class: "from" }, icon(isWeb(address({ url, link })) ? "web" : "file"), el("span", {}, dated ? `${from}, ${published(date)}` : from)),
    copy && el("span", { class: "from" }, icon("shut"), el("span", {}, /^https:\/\/web\.archive\.org\/web\/\d{8}/.test(copy)
      ? ["Read in an ", el("a", { href: copy, target: "_blank", rel: "noopener noreferrer" }, "archived copy"), ` of ${published(copy.slice(28, 36).replace(/(....)(..)(..)/, "$1-$2-$3"))}`]
      : ["Full text from a ", el("a", { href: copy, target: "_blank", rel: "noopener noreferrer" }, "free copy")])),
    KINDS[kind] && el("span", { class: `badge${WEAK.includes(kind) ? " weak" : ""}` }, icon(kind), KINDS[kind]),
    same_as && el("span", {}, `Same ${why} as source ${same_as}`));
}

export const sourceLink = (source) => (isWeb(address(source))
  ? el("a", { href: address(source), target: "_blank", rel: "noopener noreferrer", dir: "auto" }, source.title || address(source))
  : el("span", { dir: "auto" }, source.title));

/** A source as it is shown everywhere: its number, if it has one, its title, and the lines about it. */
export const heading = (source) => el("div", { class: "source" },
  source.n && el("b", { class: "num" }, source.n),
  el("div", {}, el("p", { class: "name" }, sourceLink(source)), about(source)));

/** Words that really are in a source. Nothing else in the app is highlighted. `place` has what stands before
 *  and after them there, if that is to be shown. */
export const quote = (text, { before, after } = {}) => el("blockquote", { dir: "auto" },
  before && [el("span", { class: "around" }, before), " "], el("mark", {}, text),
  after && [/^[.,;:!?)]/.test(after) ? "" : " ", el("span", { class: "around" }, after)]);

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
      return el("p", { class: "found" }, sign("round", "done", id),
        el("span", {}, "Found by ", el("a", { href: `#${run.id}/q${id}`, "data-kin": `part-q${id}` }, `researcher ${id}`),
          found.preview && ", in a search preview. The page was not read in full"));
    }
  }
  return null;
}

/** The note beside a statement: what the cited source says, word for word. */
export function note(run, { n, statement }, close) {
  const source = run.sources.find((s) => s.n === n);
  if (!source) return null;
  return el("div", { class: "note-card", id: "note", role: "group", "aria-label": `Quotes from source ${n}` },
    heading(source),
    closest(statement, source.evidence).map((item) => [
      quote(item.quote, item), provenance(run, source.url, item.quote)]),
    el("button", { type: "button", class: "quiet", onclick: close }, icon("cross"), "Close"));
}

const FOUND = {
  same: ["tick", "The quotes are still there"], changed: ["alert", "The page has changed, and some quotes are gone"],
  gone: ["alert", "The page has changed, and the quotes are gone"], closed: ["shut", "The page could not be opened"],
};
/** How the page of a source was found when it was opened again. */
function again(run, { url }) {
  const [name, text] = FOUND[run.checkedAgain?.sources[url]] ?? [];
  return text && el("p", { class: `again${name === "tick" ? "" : " weak"}` }, icon(name), el("span", {}, `${text}.`));
}

/** The numbered list at the end of a report, with every quote used, and the way back to the parts that cite
 *  each source. `cited` tells which: source number -> headings. */
export const sourceList = (run, cited) => el("ol", { class: "sources" }, run.sources.map((source) =>
  el("li", { "data-key": `source-${source.n}`, "data-kin": `source-${source.n}` },
    heading(source),
    el("p", { class: "cited" }, !cited.has(source.n) ? "Not cited in the text" : cited.get(source.n).size > 0
      && ["Cited in ", [...cited.get(source.n)].map(({ id, text }, i) => [i > 0 && ", ",
        el("a", { href: `#${run.id}/${id}`, dir: "auto" }, text)])]),
    again(run, source),
    el("details", {},
      el("summary", {}, source.evidence.length === 1 ? "1 quote used" : `${source.evidence.length} quotes used`),
      source.evidence.map((item) => quote(item.quote))))));

/** One thing a researcher found: the claim, the quote, and what speaks against it, if anything. */
export function finding(run, f) {
  const out = thrownOut(run, f), doubt = out || run.rejected[f.id];
  const yours = out === LEFT_OUT ? "You left this out" : run.pinned.includes(f.id) ? "You insisted on this one"
    : run.rejected[f.id] === null && "You took this back in";
  return el("li", { class: `row finding${out ? " out" : ""}`, "data-key": f.id },
    el("div", {},
      f.claim !== f.quote && el("p", { dir: "auto" }, f.claim),
      out ? el("blockquote", { dir: "auto" }, el("s", {}, f.quote)) : quote(f.quote)),
    el("div", { class: "side" },
      yours ? el("p", { class: "yours" }, yours)
        : doubt && el("p", { class: "objection" }, `${out ? "Thrown out" : "Doubted"}. ${doubt}`),
      f.url && heading({ ...f, n: null }),
      f.preview && el("p", {}, "From a search result or abstract. The full text was not read"),
      f.confidence === "low" && !out && el("p", {}, "The researcher was not sure about this one")));
}
