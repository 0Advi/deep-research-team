/** The whole pipeline as a list, from the planner to the report: what is done, what is happening and
 *  what is still to come. The thread, the status line and "How it was researched" all draw from it.
 *
 *  To show a new agent, add a `stage(...)` call where it does its work. */

import { number, plural } from "../format.js";
import { kept, laneState, thrownOut } from "./state.js";

/** What the first unfinished stage is doing, by the status of the run. */
const NOW = { running: "live", waiting: "yours", stopped: "paused", failed: "failed", done: "done" };

/** Returns [{ id, kind, name, state, note, ... }]. `state` is "todo", "live", "yours" (waiting for the
 *  reader), "paused", "failed" or "done". */
export function stages(run) {
  const list = [];
  let reached = true;
  const stage = (id, kind, name, finished, notes, more = {}) => {
    const state = finished ? "done" : reached ? NOW[run.status] : "todo";
    reached &&= finished;
    list.push({ id, kind, name, state, note: notes[state] ?? notes.live ?? "", ...more });
  };

  const [first] = run.rounds;
  const planned = run.plan ?? first?.questions; // what the planner wrote, not what you made of it
  const waiting = run.status === "waiting", approved = Boolean(first) || (run.approved && !waiting);
  stage("plan", "plan", "Planner", approved || waiting, {
    todo: "Splits your question into smaller ones",
    live: run.plans ? "Working on another plan" : "Splitting your question into smaller ones",
    done: planned && `Wrote ${plural(planned.length, "question")}`,
  });
  stage("you", "you", "You", approved, {
    todo: "Check the plan",
    yours: "Check the plan",
    done: decision(run),
  });

  if (!first) {
    stage("round1", "round", "Researchers", false, {
      todo: "Search and read, one for each question", live: "Getting started",
    }, { lanes: Array(run.plan?.length ?? 4).fill(null) });
    stage("review1", "review", "Reviewer", false, { todo: "Throws out weak evidence" });
  }
  run.rounds.forEach((round, i) => {
    const lanes = round.questions.map((question) => {
      const lane = run.lanes[question.id];
      return { ...question, ...lane, state: laneState(run, lane) };
    });
    const done = lanes.filter((lane) => lane.state === "done").length;
    const more = i < run.rounds.length - 1;
    stage(`round${i + 1}`, "round", "Researchers", done === lanes.length, {
      live: `${done} of ${lanes.length} done`,
    }, { lanes, round: i + 1, finished: done });
    stage(`review${i + 1}`, "review", "Reviewer", Boolean(round.review), {
      todo: "Throws out weak evidence",
      live: "Judging the evidence",
      done: round.review && verdict(round.review, lanes, more),
    }, { review: round.review, more });
  });

  const drafts = [...run.drafts];
  if (!drafts.length || drafts.at(-1).problems) drafts.push({ count: 0, problems: null, planned: true });
  drafts.forEach((draft, i) => {
    const last = i === drafts.length - 1;
    const checked = Boolean(draft.problems) || run.report !== null;
    const which = drafts.length > 1 ? `the ${["first", "second"][i] ?? "next"} draft` : "the draft";
    stage(`write${i + 1}`, "write", "Writer", checked || draft.count > 0, {
      todo: "Drafts the report",
      live: i ? "Correcting the draft" : "Writing the draft",
      done: draft.planned ? "Had no evidence to write from" : `Wrote ${which}`,
    }, { draft });
    stage(`check${i + 1}`, "check", "Fact checker", checked, {
      todo: "Compares each statement with its quotes",
      live: `Comparing ${plural(draft.count, "statement")} with the quotes`,
      done: draft.problems ? `Sent it back: ${plural(draft.problems.length, "objection")}`
        : last && outcome(run, draft),
    }, { draft });
  });
  stage("report", "report", "Report", run.report !== null, {
    todo: "With a quote behind every claim", live: "Almost ready", done: "Ready to read",
  });
  return list;
}

function decision(run) {
  if (!run.plan) return "Started without a check";
  const approved = new Set(run.plan.map((q) => q.question));
  const { questions } = run.rounds[0] ?? { questions: run.plan };
  const same = questions.length === approved.size && questions.every((q) => approved.has(q.question));
  const again = run.plans > 1 ? "Asked for another plan, then " : "";
  const what = same ? "approved it" : "changed it";
  return again ? again + what : same ? "Approved the plan" : "Changed the plan";
}

function verdict(review, lanes, more) {
  const out = Object.keys(review.rejected).length;
  const text = out ? `Threw out ${plural(out, "finding")}`
    : lanes.some((lane) => lane.findings?.length) ? "Kept every finding" : "Had no evidence to judge";
  return more ? `${text}, asked for more` : text;
}

function outcome(run, draft) {
  if (run.doubts.length) return `Doubts ${plural(run.doubts.length, "statement")}`;
  return draft.count ? `Checked ${plural(draft.count, "statement")}` : "Nothing to check";
}

/** The run in a few words, for the status line and the tab's title. */
export function headline(run) {
  if (run.status === "stopped") return "Stopped";
  if (run.status === "failed") return "Stopped by a problem";
  if (run.status === "done") return "Report ready";
  if (run.status === "waiting") return "Your turn: check the plan";
  if (run.approved && !run.rounds.length) return "Starting the research";
  const now = stages(run).find((stage) => stage.state !== "done");
  return {
    plan: () => (run.plans ? "Planning again" : "Planning"),
    round: () => `${now.round > 1 ? "Filling gaps" : "Researching"}, ${now.finished} of ${now.lanes.length} done`,
    review: () => "Reviewing the evidence",
    write: () => (run.drafts.at(-1)?.problems || run.drafts.length > 1 ? "Correcting the draft" : "Writing the report"),
    check: () => `Checking ${plural(now.draft.count, "statement")}`,
  }[now?.kind]?.() ?? "Finishing";
}

/** One sentence on how much work went into the evidence. */
export function effort(run) {
  const lanes = Object.values(run.lanes);
  const steps = lanes.flatMap((lane) => lane.steps);
  const findings = lanes.flatMap((lane) => lane.findings ?? []);
  const count = (stage) => steps.filter((step) => step.stage === stage).length;
  const out = findings.filter((f) => thrownOut(run, f)).length;
  const good = lanes.reduce((sum, lane) => sum + kept(run, lane), 0);
  return `${plural(lanes.length, "researcher")} made ${plural(count("searching"), "search", "searches")} and `
    + `opened ${plural(count("reading"), "page")}. ${plural(good, "quote")} passed the checks`
    + (out ? ` and ${number(out)} ${out === 1 ? "was" : "were"} thrown out.` : ".");
}
