/** What each agent did, step by step, and the evidence it brought back. */

import { el } from "../dom.js";
import { duration, plural, time, when } from "../format.js";
import { finding } from "./evidence.js";
import { objection } from "./report.js";
import { effort, stages } from "./stages.js";
import { kept } from "./state.js";

const PLACES = [["Papers: ", "journal articles"], ["Your documents: ", "your documents"], ["", "the web"]];

/** A step in words, while it happens or afterwards. */
function phrase({ stage, detail }, past) {
  if (stage === "searching") {
    const [prefix, place] = PLACES.find(([start]) => detail.startsWith(start));
    return `${past ? "Searched" : "Searching"} ${place} for “${detail.slice(prefix.length)}”`;
  }
  if (stage === "reading") return `${past ? "Opened" : "Reading"} “${detail}”`;
  if (stage === "checking") return `${past ? "Matched" : "Matching"} quotes to their sources`;
  if (stage === "thinking") return past ? "" : "Deciding what to do next";
  if (stage === "failed") return "Failed";
  if (stage === "restarted") return past ? "Was stopped here, then started over" : "Starting over";
  return detail;
}

/** The step a researcher is on. */
export function doing(lane) {
  const step = lane.steps.at(-1);
  return { text: phrase(step, false), at: step.at };
}

/** The steps in turns. What a researcher does in one turn, it does at the same time. */
function turns(steps) {
  const list = [[]];
  for (const step of steps) {
    if (step.stage === "thinking" || step.stage === "restarted") list.push([]);
    list.at(-1).push(step);
  }
  return list.filter((turn) => turn.length);
}

function log(lane) {
  if (!lane.steps.length) return null;
  const count = (stage) => lane.steps.filter((step) => step.stage === stage).length;
  const live = lane.state === "live";
  const list = turns(lane.steps);
  const entries = list.map((turn, i) => {
    const now = live && i === list.length - 1;
    const shown = now && turn.length > 1 ? turn.filter((step) => step.stage !== "thinking") : turn;
    const lines = shown.map((step) => phrase(step, !now)).filter(Boolean);
    const { at } = turn[0];
    return lines.length > 0 && el("li", { class: `row${now ? " now" : ""}` },
      el("div", {}, lines.map((text) => el("p", { dir: "auto" }, text))),
      at && el("p", { class: "side" }, now
        ? el("time", { "data-since": shown.at(-1).at }, duration((Date.now() - shown.at(-1).at) / 1000, true))
        : time(at)));
  });
  const sums = [plural(count("searching"), "search", "searches"), `${plural(count("reading"), "page")} opened`];
  // The key changes when the work goes on after a stop, so that it opens again.
  return el("details", { open: live, "data-key": `log-${count("restarted")}` },
    el("summary", {}, sums.filter((sum) => !sum.startsWith("0")).join(", ") || "First steps"),
    el("ol", { class: "log" }, entries));
}

function evidence(run, lane) {
  if (!lane.findings) return lane.state === "todo" && el("p", { class: "quiet-text" }, "Waiting to start");
  if (!lane.findings.length) return el("p", {}, `${lane.note || "Found nothing usable"}.`);
  const good = kept(run, lane), out = lane.findings.length - good;
  return el("details", { open: run.report === null, "data-key": "evidence" },
    el("summary", {}, `${plural(good, "quote")} kept${out ? `, ${out} thrown out` : ""}`),
    el("ul", {}, lane.findings.map((f) => finding(run, f))));
}

const part = (id, title, side, ...content) =>
  el("section", { class: "part", id, tabindex: "-1", "data-key": id },
    el("div", { class: "row" }, el("h3", { dir: "auto" }, title), side && el("p", { class: "side" }, side)),
    content);

/** The server marks a question that the reader changed in the plan. */
const reason = (why) => (why === "Edited by the user" ? "You wrote this question" : why);

/** How each kind of stage is told. Kinds without an entry only appear in the thread. */
const PARTS = {
  plan: (run, stage) => (stage.state === "done" && !run.memories.length ? null
    : part("plan-part", "Planner", null,
      stage.state !== "done" && el("p", {}, `${stage.note}. Each question goes to its own researcher.`),
      memories(run))),
  round: (run, stage) => stage.lanes.filter(Boolean).map((lane) => part(`q${lane.id}`, lane.question, `Researcher ${lane.id}`,
    lane.why && el("p", { class: "quiet-text", dir: "auto" }, reason(lane.why)),
    lane.state === "failed" && el("p", { class: "objection" }, "Failed. Continue to try this one again."),
    log(lane), evidence(run, lane))),
  review: (run, stage) => part(stage.id, "Reviewer", null,
    stage.review ? el("p", { dir: "auto" }, stage.review.assessment) : el("p", {}, `${stage.note}.`),
    stage.review && el("p", { class: "quiet-text" }, `${stage.note}.`),
    stage.review?.gaps.length > 0 && [
      el("p", {}, stage.more ? "New questions for the team:" : "Left open:"),
      el("ul", { class: "bullets" }, stage.review.gaps.map((gap) => el("li", { dir: "auto" }, gap.question))),
    ]),
  check: (run, stage) => part(stage.id, "Fact checker", null,
    el("p", {}, `${stage.note}.`),
    stage.draft.problems && el("ul", {}, stage.draft.problems.map(objection).map(({ statement, reason }) =>
      el("li", { class: "row finding" },
        el("p", { dir: "auto" }, statement), reason && el("p", { class: "side objection" }, reason))))),
};

/** Earlier reports that the planner looked at. */
export const memories = (run) => run.memories.length > 0 && el("details", { "data-key": "memories" },
  el("summary", {}, `Planned with ${plural(run.memories.length, "earlier report")} in mind`),
  el("ul", { class: "plain" }, run.memories.map((memory) => el("li", {},
    el("p", { dir: "auto" }, el("strong", {}, memory.question)),
    el("p", { dir: "auto" }, memory.summary),
    memory.date && el("p", { class: "quiet-text" }, when(`${memory.date}T12:00`).replace(/ at .*/, ""))))));

export function work(run) {
  if (run.status === "waiting") return null;
  const list = stages(run).filter((stage) => stage.state !== "todo" && PARTS[stage.kind]);
  return [
    el("h2", {}, run.report === null ? "The team at work" : "How it was researched"),
    run.report !== null && el("p", { class: "effort" }, effort(run)),
    list.map((stage) => PARTS[stage.kind](run, stage)),
  ];
}
