/** What each of the team did, step by step, and the evidence it brought back. */

import { el } from "../dom.js";
import { duration, plural, published, time } from "../format.js";
import { icon, sign } from "../icons.js";
import { ruling } from "./disputes.js";
import { finding } from "./evidence.js";
import { objection } from "./report.js";
import { effort, stages } from "./stages.js";
import { kept, waitsFor } from "./state.js";

const PLACES = [["Papers: ", "journal articles"], ["Your documents: ", "your documents"], ["", "the web"]];

/** A step in words, while it happens or afterwards. */
function phrase({ stage, detail }, past) {
  if (stage === "searching") {
    const [prefix, place] = PLACES.find(([start]) => detail.startsWith(start));
    return `${past ? "Searched" : "Searching"} ${place} for “${detail.slice(prefix.length)}”`;
  }
  if (stage === "opening") return past ? "" : "Opening the best results";
  if (stage === "reading") return `${past ? "Opened" : "Reading"} “${detail}”`;
  if (stage === "unreadable") return detail ? `Could not open “${detail}”` : "Could not open any of the results";
  if (stage === "checking") return `${past ? "Matched" : "Matching"} quotes to their sources`;
  if (stage === "thinking") return past ? "" : "Deciding what to do next";
  if (stage === "failed") return "Failed";
  if (stage === "restarted") return past ? "Was stopped here, then started over" : "Starting over";
  return detail;
}

const DRAWN = { searching: "round", opening: "read", reading: "read", unreadable: "shut", checking: "match", restarted: "again", failed: "cross" };

/** The step a researcher is on. */
export function doing(lane) {
  const step = lane.steps.at(-1);
  return { text: phrase(step, false), at: step.at };
}

const STARTS = ["thinking", "opening", "checking", "restarted"]; // what comes after one of these belongs to it

/** The steps in turns. What a researcher does in one turn, it does at the same time. */
function turns(steps) {
  const list = [[]];
  for (const step of steps) {
    if (STARTS.includes(step.stage)) list.push([]);
    list.at(-1).push(step);
  }
  return list.filter((turn) => turn.length);
}

function log(run, lane) {
  if (!lane.steps.length) return null;
  const count = (stage) => lane.steps.filter((step) => step.stage === stage).length;
  const live = lane.state === "live";
  const list = turns(lane.steps);
  const entries = list.map((turn, i) => {
    const now = live && i === list.length - 1;
    const shown = now && turn.length > 1 ? turn.filter((step) => step.stage !== "thinking") : turn;
    const lines = shown.map((step) => [step.stage, phrase(step, !now)]).filter(([, text]) => text);
    const { at } = turn[0];
    return lines.length > 0 && el("li", { class: now && "now" },
      lines.map(([stage, text]) => el("p", {}, icon(DRAWN[stage] ?? "think"), el("span", { dir: "auto" }, text))),
      at && el("p", { class: "when" }, now
        ? el("time", { "data-since": shown.at(-1).at }, duration((Date.now() - shown.at(-1).at) / 1000, true))
        : time(at)));
  });
  // While somebody works, the newest step comes first, so that it stays in view. It goes on like that for as
  // long as you are here: a list that turns around loses its reader. Next time it is a record.
  const newest = run.lanes[lane.id].watched ||= live;
  const sums = [plural(count("searching"), "search", "searches"), `${plural(count("reading"), "page")} opened`];
  // The key changes when the work goes on after a stop, so that it opens again.
  return el("details", { open: live, "data-key": `log-${count("restarted")}` },
    el("summary", {}, sums.filter((sum) => !sum.startsWith("0")).join(", ") || "First steps"),
    el("ol", { class: "log", "data-newest": newest }, entries));
}

function evidence(run, lane) {
  if (!lane.findings) return lane.state === "todo" && el("p", { class: "quiet-text" }, "Waiting to start");
  if (!lane.findings.length) return el("p", {}, `${lane.note || "Found nothing usable"}.`);
  const good = kept(run, lane), out = lane.findings.length - good;
  return el("details", { open: run.report === null && run.status !== "waiting", "data-key": "evidence" },
    el("summary", {}, `${plural(good, "quote")} kept${out ? `, ${out} left out` : ""}`),
    el("ul", {}, lane.findings.map((f) => finding(run, f))));
}

/** What one of the team did. The line goes on from its sign, down beside the words. */
const part = ({ id, kind, state, number }, title, ...content) =>
  el("section", { class: `part by-${kind} ${state}${number ? " lane" : ""}`, id, tabindex: "-1", "data-key": id },
    sign(kind, state, number), el("h3", { dir: "auto", "data-kin": `part-${id}` }, title), content);

/** How the server marks questions that came from the reader, and how the page says it. */
const REASONS = {
  "Edited by the user": "You wrote this question",
  "Added by the user": "You added this question",
  "Asked for by the user": "You asked for this before the report was written",
};

/** How each kind of stage is told. Kinds without an entry only appear in the thread. */
const PARTS = {
  plan: (run, stage) => (stage.state === "done" && !run.memories.length ? null
    : part({ ...stage, id: "plan-part" }, "Planner",
      stage.state !== "done" && el("p", {}, `${stage.note}. Each question goes to its own researcher.`),
      memories(run))),
  round: (run, stage) => stage.lanes.filter(Boolean).map((lane) => part(
    { id: `q${lane.id}`, kind: "round", state: lane.state, number: lane.id }, lane.question,
    el("p", { class: "quiet-text" },
      el("strong", {}, stage.reused ? "From the earlier version" : `Researcher ${lane.id}`), " ",
      el("span", { dir: "auto" }, REASONS[lane.why] ?? lane.why)),
    lane.state === "failed" && el("p", { class: "objection" }, "Failed. Continue to try this one again."),
    // What somebody brought back stands before how they found it.
    lane.findings ? [evidence(run, lane), log(run, lane)] : [log(run, lane), evidence(run, lane)])),
  review: (run, stage) => part(stage, "Reviewer",
    stage.review ? el("p", { dir: "auto" }, stage.review.assessment) : el("p", {}, `${stage.note}.`),
    stage.review && el("p", { class: "quiet-text" }, `${stage.note}.`),
    stage.review?.gaps.length > 0 && [
      el("p", {}, stage.asks ? "New questions for the team:" : "Left open:"),
      el("ul", { class: "bullets" }, stage.review.gaps.map((gap) => el("li", { dir: "auto" }, gap.question))),
    ]),
  judge(run, stage) {
    const missing = stage.sent ? "A researcher was sent to look into it"
      : stage.state === "done" ? "Not judged" : "Not judged yet";
    return part(stage, "Judge",
      el("p", {}, `${stage.note}.`),
      stage.cases.length > 0 && el("ul", {}, stage.cases.map((item) => el("li", { class: "row finding" },
        el("p", { dir: "auto" }, item.about),
        el("p", { class: "side", dir: "auto" }, `${ruling(item, missing)}. ${item.reason}`)))));
  },
  check: (run, stage) => part(stage, "Fact checker",
    el("p", {}, `${stage.note}.`),
    stage.draft.problems && el("ul", {}, stage.draft.problems.map(objection).map(({ statement, reason }) =>
      el("li", { class: "row finding" },
        el("p", { dir: "auto" }, statement), reason && el("p", { class: "side objection" }, reason))))),
};

/** Earlier reports that the planner looked at. */
export const memories = (run) => run.memories.length > 0 && el("details", { class: "memories", "data-key": "memories" },
  el("summary", {}, `Planned with ${plural(run.memories.length, "earlier report")} in mind`),
  el("ul", {}, run.memories.map((memory) => el("li", {},
    el("p", { dir: "auto" }, el("strong", {}, memory.question)),
    el("p", { dir: "auto" }, memory.summary),
    memory.date && el("p", { class: "quiet-text" }, published(memory.date))))));

/** Who is at work, and the way there: once somebody has come back, that is below everything found so far. */
function going(run, { id, kind, name, note, state, round, lanes, finished } = {}) {
  if (state !== "live" || kind === "plan" || (round === 1 && !finished)) return null;
  const busy = (lanes ?? []).filter((lane) => lane.state === "live"), [one] = busy;
  const alone = busy.length === 1; // a small computer sends one after another
  return el("a", { class: "going", href: `#${run.id}/${lanes ? `q${(one ?? lanes[0]).id}` : id}`, "data-key": "going" },
    sign(kind, "live", alone ? one.id : null),
    el("p", {}, el("strong", {}, alone ? `Researcher ${one.id}` : name), " ", alone ? doing(one).text : note));
}

export function work(run) {
  if (waitsFor(run) === "plan" || (run.status === "queued" && !run.rounds.length)) return null;
  const list = stages(run).filter((stage) => stage.state !== "todo" && PARTS[stage.kind]);
  const last = list.at(-1);
  return [
    el("h2", {}, run.report === null ? "The team at work" : "How it was researched"),
    run.report !== null && el("p", { class: "effort" }, effort(run)),
    going(run, last),
    list.map((stage) => PARTS[stage.kind](run, stage)),
  ];
}
