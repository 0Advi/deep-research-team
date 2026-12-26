/** The proof behind the text: sources, quotes, and the note that a citation opens. */

import { el } from "../dom.js";
import { plural, published } from "../format.js";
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
const isWeak = ({ kind, study }) => ["press_release", "community"].includes(kind) || /little-known|retracted/.test(study);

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

/** The lines about a source: where it is from, what it is, and whether it stands alone. Of a paper it is known
 *  what kind of study it is, and how often it is cited. */
export function about({ url, link, copy, title, kind, date, study, same_as, why, orders }) {
  const from = place({ url, link, title }), what = study ? study[0].toUpperCase() + study.slice(1) : KINDS[kind];
  const dated = date && !from.includes(date.slice(0, 4)); // a journal comes with its year
  return el("p", { class: "about" },
    el("span", { class: "from" }, icon(isWeb(address({ url, link })) ? "web" : "file"), el("span", {}, dated ? `${from}, ${published(date)}` : from)),
    copy && el("span", { class: "from" }, icon("shut"), el("span", {}, /^https:\/\/web\.archive\.org\/web\/\d{8}/.test(copy)
      ? ["Read in an ", el("a", { href: copy, target: "_blank", rel: "noopener noreferrer" }, "archived copy"), ` of ${published(copy.slice(28, 36).replace(/(....)(..)(..)/, "$1-$2-$3"))}`]
      : ["Full text from a ", el("a", { href: copy, target: "_blank", rel: "noopener noreferrer" }, "free copy")])),
    what && el("span", { class: `badge${isWeak({ kind, study }) ? " weak" : ""}` }, icon(study ? "paper" : kind), what),
    orders > 0 && el("span", { class: "badge weak" }, icon("guard"), "Gave orders to AI, which were left out"),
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
export const quote = (text, { before, after, id } = {}) => el("blockquote", { dir: "auto", "data-key": id },
  before && [el("span", { class: "around" }, before), " "], el("mark", {}, text),
  after && [/^[.,;:!?)]/.test(after) ? "" : " ", el("span", { class: "around" }, after)]);

const words = (text) => new Set(text.toLowerCase().match(/[\p{L}\p{N}]{3,}|\d+/gu));

/** The quotes of a source, the one that fits a citation best first. What counts are the words between it and the
 *  citation before, or the whole statement if those are few. A figure that both have tells more than a word. */
export function closest(evidence, clause, statement) {
  const wanted = words(clause.trim().split(/\s+/).length < 4 ? statement : clause);
  const fit = ({ claim, quote }) => [...words(`${claim} ${quote}`)]
    .reduce((sum, word) => sum + (!wanted.has(word) ? 0 : /\d/.test(word) ? 3 : 1), 0);
  return evidence.map((item) => [fit(item), item]).sort((a, b) => b[0] - a[0]).map(([, item]) => item);
}

/** Where a quote can be read: the address of the page that it was read on, with its first and last words. The
 *  browser goes to them and marks them. If they are not there any more, the page opens as usual. */
export function passage({ copy, link, url }, { quote, preview }) {
  const page = copy || link || url, all = quote.split(/\s+/);
  if (!isWeb(page) || preview) return isWeb(page) ? page : "";
  const some = (list) => encodeURIComponent(list.join(" ").replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "")).replace(/-/g, "%2D");
  return `${page.split("#")[0]}#:~:text=${all.length > 9 ? `${some(all.slice(0, 4))},${some(all.slice(-4))}` : some(all)}`;
}

/** Who of several researchers found a quote. */
function finder(run, url, text) {
  const lanes = Object.entries(run.lanes);
  const [id] = lanes.find(([, lane]) => lane.findings?.some((f) => f.url === url && f.quote === text)) ?? [];
  return id && lanes.length > 1 && el("a", { class: "by", href: `#${run.id}/q${id}`, "data-kin": `part-q${id}`,
    "aria-label": `Found by researcher ${id}` }, sign("round", "done", id));
}

/** The note beside a citation: the words behind it first, in their place, and then whose they are. `why` is what
 *  the fact checker has against the statement. The arrows go on to the next citation, so that a whole report
 *  can be checked from here, and view.js writes between them how far that is. */
export function note(run, { n, statement, clause, why, sources }, view) {
  const source = sources.find((s) => s.n === n);
  if (!source) return null;
  const [best, ...more] = closest(source.evidence, clause, statement), open = passage(source, best);
  const step = (id, name, by) => el("button", { type: "button", class: "quiet", id, "aria-label": name,
    onclick: () => view.step(by) }, icon(by < 0 ? "back" : "next"));
  return el("div", { class: "note-card", id: "note", role: "group", tabindex: "-1", "data-key": "note", "aria-label": `Quotes from source ${n}` },
    why && el("p", { class: "why" }, icon("alert"), el("span", { dir: "auto" }, why)),
    quote(best.quote, best),
    best.preview && el("p", { "data-key": "preview" }, source.kind === "paper" ? "From the abstract. The full text was not read."
      : "From a search preview. The page was not read in full."),
    heading(source),
    el("div", { class: "ways", "data-key": "ways" },
      view.canRead?.(n) && el("button", { type: "button", class: "bare link open-at", onclick: () => view.readOn() }, icon("read"), "Read it in its place"),
      open && el("a", { class: "open-at", href: open, target: "_blank", rel: "noopener noreferrer" }, icon("web"),
        best.preview ? "Open the page" : "Open the page at this quote"),
      finder(run, source.url, best.quote)),
    more.length > 0 && el("details", { "data-key": `more-${n}` }, el("summary", {}, `${plural(more.length, "more quote")} from it`),
      more.map((item) => quote(item.quote))),
    el("div", { class: "turn", "data-key": "turn" },
      step("note-back", "The citation before", -1), el("span", { id: "note-where" }), step("note-next", "The next citation", 1),
      el("button", { type: "button", class: "quiet", "aria-label": "Close", onclick: () => view.toggleNote(null) }, icon("cross"))));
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
 *  each source. `cited` tells which (report.js, `citedIn`). With `onlyPaper` it is not on the screen, but printed. */
export const sourceList = (run, cited, onlyPaper = false) => el("ol", { class: `sources${onlyPaper ? " paper-only" : ""}`, "data-key": `list${onlyPaper}` }, run.sources.map((source) =>
  el("li", { id: !onlyPaper && `source-${source.n}`, tabindex: "-1", "data-key": `source-${source.n}`, "data-kin": `source-${source.n}` },
    heading(source),
    el("p", { class: "cited" }, !cited.has(source.n) ? "Not cited in the text" : cited.get(source.n).parts.size > 0
      && ["Cited in ", [...cited.get(source.n).parts].map(({ id, text }, i) => [i > 0 && ", ",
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
