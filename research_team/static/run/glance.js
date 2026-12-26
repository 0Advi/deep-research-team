/** What a report rests on, in a few lines right below its short answer: on which side its sources stand or how
 *  much it leans on each of them, what kind they are, and how its statements fared with the fact checker. */

import { act, el } from "../dom.js";
import { RECORDED } from "../edition.js";
import { number, plural } from "../format.js";
import { icon } from "../icons.js";
import { start } from "../runs.js";
import { changed } from "./again.js";
import { origin } from "./evidence.js";
import { claims, holds, leaning } from "./map.js";

const MOST_NAMED = 8; // pieces of a bar with a name. If there are more, they only have room for their numbers
const SIDES = [["yes", "says yes", "say yes"], ["no", "says no", "say no"], ["open", "leaves it open", "leave it open"]];
// What a source can be, the strongest kinds first. Papers are told apart by the kind of study (papers.py).
const KINDS = [["review of studies", "reviews of studies"], ["trial", "trials"], ["public body", "public bodies"], ["study", "studies"],
  ["paper", "papers"], ["overview", "overviews"], ["laboratory or animal study", "laboratory or animal studies"],
  ["university", "universities"], ["document of yours", "documents of yours"], ["web site", "web sites"],
  ["site where anyone can post", "sites where anyone can post"], ["press release", "press releases"], ["retracted paper", "retracted papers"]];
const CALLED = { official: "public body", university: "university", document: "document of yours", press_release: "press release",
  community: "site where anyone can post" };

function called({ kind, study }) {
  if (kind !== "paper") return CALLED[kind] ?? "web site";
  const [what] = (study ?? "").split(/,| in a little-known/);
  return KINDS.some(([one]) => one === what) ? what : "paper";
}

/** The kinds of some sources in words, such as "1 review of studies, 3 web sites". */
export const kinds = (sources) => KINDS.map(([one, many]) => [sources.filter((source) => called(source) === one).length, one, many])
  .filter(([count]) => count).map((of) => plural(...of)).join(", ");

/** When they were published, in a sentence, or nothing if none of them says so. */
export function years(sources) {
  const list = sources.map(({ date }) => (date ?? "").slice(0, 4)).filter(Boolean).sort();
  if (!list.length) return "";
  const when = list[0] === list.at(-1) ? `in ${list[0]}` : `${list[0]} to ${list.at(-1)}`;
  return ` Published ${when}${list.length < sources.length ? ", where they give a date" : ""}.`;
}

/** How many of these sources stand on their own: a copy counts with its original, if that is there too. */
const apart = (sources) => new Set(sources.map(({ n, same_as }) => (sources.some((other) => other.n === same_as) ? same_as : n))).size;

/** A source as a piece of a bar, as long as `size` says. Its citations in the text answer to it, and it leads to
 *  its place in the list of sources. */
const piece = (run, source, size, { named, cited, copy }) => el("a", { href: `#${run.id}/source-${source.n}`, "data-kin": `source-${source.n}`,
  class: [["press_release", "community"].includes(source.kind) && "weak", copy && "copy"].filter(Boolean).join(" ") || null, vars: { "--n": size },
  "aria-label": `Source ${source.n}, ${origin(source)}, ${cited ? `cited ${cited === 1 ? "once" : `${number(cited)} times`}` : "not cited"}` },
el("b", {}, source.n), named && !copy && el("span", {}, origin(source)));

/** For a question that yes or no can answer: who says what. */
function divided(run, cited) {
  const named = run.sources.length <= MOST_NAMED;
  return el("div", { class: "divided" }, SIDES.map(([side, one, many]) => {
    const sources = run.balance[side].map((n) => run.sources.find((source) => source.n === n)).filter(Boolean), count = apart(sources);
    return count > 0 && el("div", { class: side, vars: { "--n": count } },
      el("p", {}, el("strong", {}, number(count)), ` ${count === 1 ? one : many}`),
      el("div", { class: "pieces-of" }, sources.map((source) => piece(run, source, 1, { named, cited: cited.get(source.n)?.times,
        copy: sources.some(({ n }) => n === source.same_as) }))));
  }));
}

/** A line with an icon in front. What leads on from there stands at its end. */
const line = (name, className, ...words) => el("p", { class: className || null }, icon(name), el("span", {}, words));

/** For any other question: one bar for all citations. It shows at once if a report leans on a single source. */
function shares(run, cited) {
  const sources = run.sources.filter(({ n }) => cited.has(n)), named = sources.length <= MOST_NAMED;
  if (apart(sources) > 1) {
    return el("div", { class: "shares" }, sources.map((source) => piece(run, source, cited.get(source.n).times, { named, cited: cited.get(source.n).times })));
  }
  return line("alert", "look", el("strong", {}, "It rests on a single source"),
    sources.length > 1 ? `, because the ${number(sources.length)} pages have the same text or publisher.` : ".");
}

function checks(run, view, lost) {
  const count = run.drafts.at(-1)?.count, bad = run.doubts.length;
  if (!run.checked || !count || run.warnings.some((text) => text.startsWith("The fact check"))) return null;
  if (!bad) return line("tick", "", el("strong", {}, count === 1 ? "Its one statement" : `All ${number(count)} statements`), " with a source passed the fact check.");
  return line("alert", "look", el("strong", {}, `${number(Math.max(count - bad, 0))} of ${plural(count, "statement")}`), " passed the fact check. ",
    lost < bad && el("button", { type: "button", class: "bare link", onclick: view.goThrough }, `Look at the other ${bad === 1 ? "one" : number(bad)}`));
}

const corrections = ({ corrected }) => corrected.length > 0 && el("details", { "data-key": "corrected" },
  el("summary", {}, icon("write"), el("span", {}, el("strong", {}, plural(corrected.length, "statement")),
    ` ${corrected.length === 1 ? "was" : "were"} put right after the fact check. `, el("u", {}, "See what changed"))),
  el("ul", {}, corrected.map(({ before, after, reason }) => el("li", { dir: "auto" },
    el("p", {}, el("s", {}, before)), el("p", {}, after), el("p", { class: "fine" }, reason)))));

/** Pages that tried to steer the team, and what they said. Nobody of the team got to read it. */
export const guarded = ({ guarded: pages }) => pages.length > 0 && el("details", { "data-key": "guarded" },
  el("summary", {}, icon("guard"), el("span", {}, el("strong", {}, plural(pages.length, "page")), " tried to tell the team what to write. That was left out. ",
    el("u", {}, `See what ${pages.length === 1 ? "it" : "they"} said`))),
  el("ul", {}, pages.map(({ url, title, orders }) => el("li", {}, el("p", {}, el("strong", { dir: "auto" }, title), " ", el("span", { class: "fine" }, origin({ url, title }))),
    orders.map(({ why, said }) => [el("p", { class: "order", dir: "auto" }, said), el("p", { class: "fine" }, `${why}.`)])))));

/** What a quick look leaves out, and the way to real research. */
function quickly(run) {
  const error = el("p", { class: "error", role: "alert" });
  return [line("round", "", "A quick look: one researcher, and nobody reviewed the evidence. ",
    !RECORDED && el("button", { type: "button", class: "bare link", onclick: ({ currentTarget }) => act(currentTarget, error, () =>
      start({ ...run.options, question: run.question, depth: "normal", auto_approve: true })) }, "Research it in full")), error];
}

/** The box. `cited` tells how often each source is cited (report.js), and `lost` is how many of the doubted
 *  statements could not be found in the text. */
export function glance(run, view, cited, lost = 0) {
  const used = run.balance ? run.sources : run.sources.filter(({ n }) => cited.has(n)), quick = run.options.depth === "quick";
  if (!used.length && !quick && !run.changes && !run.guarded.length) return null;
  const count = apart(used);
  return el("section", { class: "glance", "aria-label": "What this report rests on", "data-key": "glance" },
    used.length > 0 && [
      run.balance ? divided(run, cited) : shares(run, cited),
      el("p", {}, count > 1 && `${plural(used.length, "source")}${count < used.length ? `, which count as ${number(count)}` : ""}: `, `${kinds(used)}.${years(used)}`,
        run.balance && " The model sorted them by what their quotes say."),
      checks(run, view, lost),
      corrections(run),
      hanging(run),
      run.disagreements.length > 0 && line("judge", "", "Sources disagree on ", el("strong", {}, plural(run.disagreements.length, "point")), ". ",
        el("a", { href: `#${run.id}/disputes` }, "See both sides")),
    ],
    guarded(run),
    changed(run),
    quick && quickly(run));
}

/** The way to the drawing, if there is one, with the most that depends on a single source. */
function hanging(run) {
  if (!holds(run)) return null;
  const list = claims(run), [[n, { alone }]] = [...leaning(run, list)].sort(([, a], [, b]) => b.alone - a.alone);
  return line("round", "", alone > 0 ? [el("strong", {}, `${number(alone)} of ${plural(list.length, "statement")}`), ` ${alone === 1 ? "rests" : "rest"} on source ${n} alone. `]
    : ["No statement rests on a single source. "], el("a", { href: `#${run.id}/map` }, "See what falls without it"));
}
