/** "Your research" on the first page. What needs you or is newest lies on top as papers, with the short
 *  answer, or with who is at work and how far. What is older is a line below them. */

import { $, el, patch, setText } from "./dom.js";
import { duration, number, plural, shorten, when } from "./format.js";
import { icon, sign } from "./icons.js";
import { heard, listen } from "./live.js";
import { exchange, glide } from "./motion.js";
import { nextLook } from "./run/again.js";
import { blocks } from "./run/markdown.js";
import { headline, stages } from "./run/stages.js";
import { worked } from "./run/state.js";
import { pieces } from "./run/thread.js";
import { doing } from "./run/work.js";
import * as runs from "./runs.js";

const PAPERS = 6; // so many entries are papers, which makes two rows of three
const FEW = 6; // up to here, looking is quicker than searching

/** How a run is doing: in words, as a sign, and what that means for you. */
const STATUS = {
  plan: ["Plan ready to check", "you", "yours", "Nobody starts before you have looked at it."],
  evidence: ["Evidence ready to choose from", "you", "yours", "The report is written from what you keep."],
  running: ["Working", "round", "live"],
  queued: ["In line", "rest", "todo", "Begins when the research before it is done."],
  stopped: ["Stopped", "rest", "paused", "Everything found so far is kept, and you can continue."],
  failed: ["Stopped by a problem", "rest", "failed", "Everything found so far is kept, and you can continue."],
  done: ["Report ready", "tick", "done"],
};
/** What the list can be narrowed down to, and what it says if there is nothing. */
const GROUPS = {
  all: ["All", ""],
  waiting: ["Waiting for you", "Nothing waits for you right now."],
  running: ["Working", "Nobody is at work right now."],
  done: ["Reports", "No report is ready yet."],
  stopped: ["Stopped", "Nothing is stopped."],
};
const groupOf = ({ status }) => ({ failed: "stopped", queued: "running" }[status] ?? status);

let group = "all";

/** What to show: the entries of a group that have all the words, and how many each group has of those.
 *  Runs that wait for you come first, then those at work, then the rest by date. */
export function arrange(list, words = "", chosen = "all") {
  const wanted = words.toLowerCase().split(/\s+/).filter(Boolean);
  const found = list.filter(({ question }) => wanted.every((word) => question.toLowerCase().includes(word)));
  const inGroup = (all, name) => all.filter((run) => name === "all" || groupOf(run) === name);
  const urgent = ({ status, place }) => (status === "waiting" ? 0 : status === "running" ? 1 : status === "queued" ? 2 + place / 1000 : 3);
  return {
    wanted,
    shown: inGroup(found, chosen)
      .sort((a, b) => urgent(a) - urgent(b) || Date.parse(b.created) - Date.parse(a.created)),
    // An empty group would be a dead end. One that is only empty because of the words stays in its place.
    counts: Object.keys(GROUPS).filter((name) => name === chosen || inGroup(list, name).length)
      .map((name) => [name, inGroup(found, name).length]),
  };
}

/* ---------- What a paper tells ---------- */

const reports = new Map(); // run id -> what `gist` made of its report, or null while it is on its way

/** The gist of a report, from the file that the server makes of it: its first words, and what stands behind
 *  them. */
export function gist(file, question) {
  const text = file.slice(question.length + 2); // the question may have several lines, like a paragraph
  const first = blocks(text.slice(0, 5000)).find((block) => block.items || ["p", "blockquote"].includes(block.tag));
  const part = (name) => text.split(`\n## ${name}\n`).slice(1).at(-1)?.split("\n## ")[0] ?? "";
  const count = (name, start) => part(name).match(start)?.length ?? 0;
  return {
    short: shorten((first?.text ?? first?.items[0].text ?? "").replace(/\[\d+(?:\s*,\s*\d+)*\]/g, "")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/[*`]/g, "").replace(/\s+(?=[.,;:!?\s])/g, "").trim(), 400),
    sources: count("Sources", /^\d+\. /gm),
    doubts: count("Statements to double-check", /^- /gm),
  };
}

async function read({ id, question }) {
  if (reports.has(id)) return;
  reports.set(id, null);
  const file = await fetch(`/api/runs/${id}/report.md`).then((response) => response.ok && response.text(), () => null);
  if (!file) return reports.delete(id); // the next time the list is drawn, it is asked for again
  reports.set(id, gist(file, question));
  drawRuns();
}

/** What goes on right now: the newest step of a researcher, or what the stage says about itself. */
function step(list) {
  const now = list.find(({ state }) => state === "live");
  const [newest] = (now?.lanes ?? []).filter((lane) => lane?.state === "live")
    .sort((a, b) => (b.steps.at(-1).at ?? 0) - (a.steps.at(-1).at ?? 0));
  return newest ? `Researcher ${newest.id}: ${doing(newest).text}` : now?.note ?? "";
}

/** What the researchers have done so far, in numbers that only grow. */
function soFar(run) {
  const lanes = Object.values(run.lanes), steps = lanes.flatMap((lane) => lane.steps);
  const count = (stage) => steps.filter((step) => step.stage === stage).length;
  const quotes = lanes.reduce((sum, lane) => sum + (lane.findings?.length ?? 0), 0);
  return [count("searching") && plural(count("searching"), "search", "searches"),
    count("reading") && `${plural(count("reading"), "page")} opened`, quotes && `${plural(quotes, "quote")} found`]
    .filter(Boolean).join(", ");
}

function body(run, means) {
  if (run.status === "running") {
    const news = heard(run.id), list = news && stages(news), text = list && step(list);
    return list && [
      el("div", { class: "short", "data-key": "now" },
        el("p", { class: "now", dir: "auto", "data-key": text }, text), el("p", { class: "so-far" }, soFar(news))),
      el("p", { class: "pieces", "data-key": "pieces", "aria-hidden": "true" }, pieces(list)),
    ];
  }
  const report = reports.get(run.id);
  return [
    el("p", { class: "short", dir: "auto", "data-key": report ? "answer" : "short" }, means ?? report?.short),
    report?.sources > 0 && el("p", { class: "facts", "data-key": "facts" }, nextLook(run) || plural(report.sources, "source"),
      report.doubts > 0 && el("span", { class: "objection" }, `${number(report.doubts)} to double-check`)),
  ];
}

/* ---------- The list ---------- */

function entry(run, i) {
  const [words, kind, shape, means] = STATUS[runs.stateOf(run)] ?? [run.status, "rest", "todo"];
  const text = run.status === "queued" ? runs.inLine(run) : words;
  const paper = i < PAPERS, news = run.status === "running" && paper && heard(run.id);
  const now = news && stages(news).find(({ state }) => state === "live");
  const asked = Date.parse(run.created);
  const since = news && worked(news) !== null ? news.since - news.seconds * 1000 : asked;
  // The question is the link, and it reaches over the whole entry. Its name stays short that way.
  return el("li", { "data-key": run.id, class: `entry by-${now?.kind ?? kind} ${groupOf(run)} ${run.status} ${paper ? "leaf" : "line"}` },
    el("div", { class: "face" },
      el("p", { class: "status", id: `is-${run.id}` },
        now ? sign(now.kind, "live") : sign(kind, shape),
        el("span", {}, run.branch_of && "New version. ", news ? headline(news) : text)),
      el("p", { class: "question", dir: "auto" },
        el("a", { href: `#${run.id}`, "aria-describedby": `is-${run.id}` }, run.question)),
      paper && el("div", { class: "body" }, body(run, means)),
      run.status === "running"
        ? el("time", { "data-since": since, "data-short": true }, duration((Date.now() - since) / 1000))
        : el("time", { datetime: run.created }, when(run.created)),
      icon("next")));
}

/** Draw the list again. An entry that has another place now glides there, and `news` is the one that made it
 *  so. If you asked for something else to be shown, that is `asked`: with words, and then it has to be there
 *  at once, or by choosing a group. */
export function drawRuns({ asked = "", news = "" } = {}) {
  const list = runs.all(), long = list.length > FEW, here = !$("home").hidden && !document.hidden;
  if (!long) { // what narrows the list down is not there, so it must not do so
    $("find").value = "";
    group = "all";
  }
  const { shown, counts, wanted } = arrange(list, $("find").value, group);
  const papers = shown.slice(0, PAPERS);

  const waiting = list.filter((run) => run.status === "waiting").length;
  $("waiting").hidden = !waiting;
  setText($("waiting-count"), String(waiting));

  $("research").classList.toggle("long", long);
  $("find-box").hidden = !long;
  $("filters").hidden = !long || counts.length < 3; // "All" and only one other are the same
  $("examples").hidden = list.length > 0;
  $("home").classList.toggle("known", list.length > 0);
  patch($("filters"), counts.map(([name, count]) => el("label", { class: "chip", "data-key": name },
    el("input", { type: "radio", name: "show", value: name, checked: name === group, onchange: () => {
      group = name;
      drawRuns({ asked: "group" });
    } }), GROUPS[name][0], " ", el("b", {}, number(count)))));

  const draw = () => {
    $("runs").dataset.papers = papers.length;
    patch($("runs"), shown.map(entry));
  };
  const order = [...$("runs").children].map((node) => node.dataset.key).join();
  if (!here || !order || asked === "words" || order === shown.map(({ id }) => id).join()) draw();
  else if (asked) exchange($("runs"), draw);
  else glide($("runs"), draw, news);
  tint(wanted);
  setText($("runs-note"), !list.length ? "Questions you ask are listed here, with their reports."
    : shown.length ? "" : wanted.length ? "No question here has these words." : GROUPS[group][1]);

  if (here) papers.filter(({ status }) => status === "done").forEach(read);
  listen(here ? papers.filter(({ status }) => status === "running") : [], drawWork);
}

/** Draw only the entries at work. The events of a run change nothing else, and they come often. */
function drawWork() {
  patch($("runs"), [...$("runs").children].map((node, i) => {
    const run = i < PAPERS && runs.find(node.dataset.key);
    return run && run.status === "running" ? entry(run, i) : node;
  }));
}

/** Tint the words that were searched for, where the browser can do it without touching the page. */
function tint(words) {
  if (!CSS.highlights) return;
  if (!words.length) return CSS.highlights.delete("found");
  const ranges = [];
  for (const { firstChild: text } of $("runs").querySelectorAll(".question a")) {
    const all = text.data.toLowerCase();
    if (all.length !== text.length) continue; // some letters get longer, and then the places would be wrong
    for (const word of words) {
      for (let at = all.indexOf(word); at >= 0; at = all.indexOf(word, at + word.length)) {
        ranges.push(new StaticRange({ startContainer: text, startOffset: at, endContainer: text, endOffset: at + word.length }));
      }
    }
  }
  CSS.highlights.set("found", new Highlight(...ranges));
}

/** The question of a run in the list, if it is in sight. */
export function questionOf(id) {
  const node = $("runs").querySelector(`[data-key="${CSS.escape(id)}"] .question`);
  const box = node?.getBoundingClientRect();
  return box?.height && box.bottom > 0 && box.top < innerHeight ? node : null;
}

export function startList() {
  $("find").oninput = () => drawRuns({ asked: "words" });
  runs.watch(([run]) => drawRuns({ news: run?.id }));
  document.addEventListener("visibilitychange", () => drawRuns()); // nobody listens while nobody looks
}
