/** The sources of a report as a table: which of them answers which question, with a stroke of the pen for each quote.
 *  It shows what a list can't: where several sources meet, and which question stayed without an answer. */

import { el } from "../dom.js";
import { number, plural } from "../format.js";
import { sign } from "../icons.js";
import { closest, origin, sourceLink } from "./evidence.js";
import { thrownOut } from "./state.js";

const KEY = "sources as"; // this browser remembers which way somebody likes better
const ROOM = matchMedia("(min-width: 40em)"); // a phone has none for a table
const KINDS = { official: "Public body", university: "University", paper: "Research paper", press_release: "Press release", community: "Anyone can post there", document: "Your document" };

/** Whether a table would tell more than the list: with several sources and several questions. */
export const fits = (run) => run.sources.length > 1 && Object.keys(run.lanes).length > 1;
export const chosen = () => ROOM.matches && localStorage.getItem(KEY) === "table";

/** The questions of the plan, each with its researcher's number. */
const questions = (run) => run.rounds.flatMap((round) => round.questions).filter(({ id }) => run.lanes[id]);

/** The questions to which nobody has found anything of use. One is answered, too, if its quotes were only left out
 *  because somebody else had brought the same ones. */
export function unanswered(run) {
  const used = new Set(run.sources.flatMap(({ url, evidence }) => evidence.map(({ quote }) => `${url} ${quote}`)));
  return questions(run).filter(({ id }) => !(run.lanes[id].findings ?? []).some(({ url, quote }) => used.has(`${url} ${quote}`)));
}

/** What to say about those, below the list and the table. */
export function open(run) {
  const list = unanswered(run);
  return list.length > 0 && Object.keys(run.lanes).length > 1 && el("p", { class: "unanswered", "data-key": "unanswered" },
    list.length === 1 ? "No source answers question " : `No source answers ${plural(list.length, "question")}: `,
    list.map(({ id, question }, i) => [i > 0 && ", ", el("a", { href: `#${run.id}/q${id}`, dir: "auto" }, `${id}. ${question}`)]));
}

/** The switch between the two. */
export const views = (view) => el("div", { class: "chips views", role: "radiogroup", "aria-label": "Show the sources as", "data-key": "views" },
  [["list", "List"], ["table", "Table"]].map(([value, name]) => el("label", { class: "chip" },
    el("input", { type: "radio", name: "views", value, checked: (value === "table") === chosen(), onchange: () => {
      localStorage.setItem(KEY, value);
      view.draw();
    } }), name)));

export function table(run, cited) {
  const list = questions(run), { balance } = run;
  const side = (n) => balance && (balance.yes.includes(n) ? "Yes" : balance.no.includes(n) ? "No" : "Open");
  const stroke = (source, finding) => {
    const out = !source.evidence.some(({ quote }) => quote === finding.quote);
    const why = out && (thrownOut(run, finding) || "Not used");
    return el("button", { type: "button", class: out ? "out" : null, title: finding.quote, "aria-label": `${out ? `Left out: ${why}. ` : ""}${finding.quote}`,
      popovertarget: "stroke", onclick: () => show(source, finding, why) });
  };
  const cell = (source, { id }) => {
    const found = (run.lanes[id].findings ?? []).filter(({ url, verified }) => verified && url === source.url);
    return el("td", {}, found.length ? el("span", { class: "strokes" }, found.map((finding) => stroke(source, finding))) : el("span", { class: "none" }, "–"));
  };
  return el("div", { class: "table", role: "group", "aria-label": "Table", tabindex: "0", "data-key": "matrix" },
    el("table", { class: "matrix" },
      el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Source"),
        list.map(({ id, question }) => el("th", { scope: "col", title: question }, sign("round", "done", id), el("span", { class: "sr" }, question))),
        balance && el("th", { scope: "col" }, "Says"), el("th", { scope: "col" }, "Cited"))),
      el("tbody", {}, run.sources.map((source) => el("tr", { id: `source-${source.n}`, tabindex: "-1", "data-kin": `source-${source.n}` },
        el("th", { scope: "row" }, el("div", { class: "source" }, el("b", { class: "num" }, source.n),
          el("div", {}, el("p", { class: "name" }, sourceLink(source)),
            el("p", { class: "about" }, [source.study || KINDS[source.kind], origin(source), (source.date ?? "").slice(0, 4)].filter(Boolean)
              .filter((text, i, all) => all.findIndex((other) => other.includes(text)) === i).join(", "))))),
        list.map((question) => cell(source, question)),
        balance && el("td", {}, side(source.n)), el("td", {}, cited.has(source.n) ? `${number(cited.get(source.n).times)}×` : "–"))))),
    el("p", { class: "key" }, el("span", {}, el("i"), "a quote the report may use"), el("span", {}, el("i", { class: "out" }), "one that was left out"),
      el("span", {}, "The numbers on top are the questions of the plan")),
    el("div", { id: "stroke", popover: "auto", class: "stroke-quote" }));
}

/** Fill the small window that a stroke opens. */
function show(source, { quote }, why) {
  const [item] = closest(source.evidence, quote, quote), box = document.getElementById("stroke"), known = item.quote === quote;
  box.replaceChildren(el("blockquote", { dir: "auto" }, known && item.before && [el("span", { class: "around" }, item.before), " "], why ? el("s", {}, quote) : el("mark", {}, quote),
    known && item.after && [" ", el("span", { class: "around" }, item.after)]), ...(why ? [el("p", { class: "objection" }, `${why}.`)] : []));
}
