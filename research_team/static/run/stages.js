/** The whole pipeline as a list, from the planner to the report: what is done, what is happening and
 *  what is still to come. The thread, the status line and "How it was researched" all draw from it.
 *
 *  To show a new agent, add a `stage(...)` call where it does its work. */

import { number, plural } from "../format.js";
import { checking, kept, laneState, thrownOut, waitsFor } from "./state.js";

/** What the first unfinished stage is doing, by the status of the run. */
const NOW = { running: "live", queued: "todo", waiting: "yours", stopped: "paused", failed: "failed", done: "done" };

/** Returns [{ id, kind, name, state, note, to, ... }]. `state` is "todo", "live", "yours" (waiting for
 *  the reader), "paused", "failed" or "done". `to` is the part of the page that shows the stage, if that
 *  has another name, or null if there is none. */
export function stages(run) {
  const list = [];
  let reached = true;
  const stage = (id, kind, name, finished, notes, more = {}) => {
    const state = finished ? "done" : reached ? NOW[run.status] : "todo";
    reached &&= finished;
    list.push({ id, kind, name, state, note: notes[state] ?? notes.live ?? "", ...more });
  };

  const [first] = run.rounds, quick = run.options.depth === "quick"; // without a plan and a reviewer
  if (!run.branch && !quick) { // a new version starts with what its first version had found
    const planned = run.plan ?? first?.questions; // what the planner wrote, not what you made of it
    const waiting = run.status === "waiting", approved = Boolean(first) || (run.approved && !waiting);
    stage("plan", "plan", "Planner", approved || waiting, {
      todo: "Splits your question into smaller ones",
      live: run.plans ? "Working on another plan" : "Splitting your question into smaller ones",
      done: planned && `Wrote ${plural(planned.length, "question")}`,
    }, { to: waiting && !first ? "plan" : approved && !run.memories.length ? null : "plan-part" });
    stage("you", "you", "You", approved, {
      todo: "Check the plan",
      yours: "Check the plan",
      done: decision(run),
    }, { to: approved ? null : "plan" });
  }

  const written = run.drafts.length > 0 || run.report !== null;
  const judge = (n, finished, cases) => {
    const judged = cases.filter((item) => item.verdict).length;
    // Some cases go to a researcher first, and are judged in the next round.
    const sent = n < run.rounds.length && cases.some((item) => item.question_id && !item.verdict);
    stage(`judge${n}`, "judge", "Judge", finished, {
      todo: "Settles where sources disagree",
      live: cases.length ? `Settling ${plural(cases.length, "disagreement")}` : "Looking for sources that disagree",
      done: !cases.length ? "Found no disagreement"
        : sent ? `Found ${plural(cases.length, "disagreement")}, asked for more`
          : `Judged ${judged < cases.length ? `${judged} of ` : ""}${plural(cases.length, "disagreement")}`,
    }, { cases, sent });
  };
  const choose = (n, chosen) => stage(`choose${n}`, "you", "You", Boolean(chosen), {
    todo: "Choose the evidence",
    yours: "Choose the evidence",
    live: "Passing on your choice",
    done: chosen && choice(chosen),
  }, { to: chosen ? null : "choose" });

  if (!first) {
    stage("round1", "round", quick ? "Researcher" : "Researchers", false, {
      todo: "Search and read, one for each question", live: "Getting started",
    }, { lanes: Array(quick ? 1 : run.lanesPlanned || (run.plan?.length ?? 4)).fill(null), to: null });
    if (!quick) stage("review1", "review", "Reviewer", false, { todo: "Throws out weak evidence" });
    if (!quick && run.options.settle_disagreements) judge(1, false, []);
    if (run.options.choose_evidence) choose(1, null);
  }
  run.rounds.forEach((round, i) => {
    const lanes = round.questions.map((question) => {
      const lane = run.lanes[question.id];
      return { ...question, ...lane, state: laneState(run, lane) };
    });
    const done = lanes.filter((lane) => lane.state === "done").length;
    const more = i < run.rounds.length - 1;
    const reused = run.branch !== null && i === 0;
    stage(`round${i + 1}`, "round", reused ? "Earlier research" : lanes.length === 1 ? "Researcher" : "Researchers", done === lanes.length, {
      live: `${done} of ${lanes.length} done`,
    }, { lanes, round: i + 1, finished: done, reused });
    // The next round may also come from the reader: with a choice of evidence, or with a new version.
    const asks = more && !round.asked && !run.branch;
    // A new version may send researchers out first, and have everything reviewed after that.
    if (round.review || (!more && !quick)) {
      stage(`review${i + 1}`, "review", "Reviewer", Boolean(round.review), {
        todo: "Throws out weak evidence",
        live: "Judging the evidence",
        done: round.review && verdict(run, round.review, lanes, asks),
      }, { review: round.review, asks });
    }
    const cases = round.cases ?? [];
    if (!quick && run.options.settle_disagreements && (!more || cases.length)) {
      judge(i + 1, more || written || Boolean(round.asked), cases);
    }
    if (round.asked || round.chosen || (run.options.choose_evidence && !more)) choose(i + 1, round.chosen);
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
    }, { draft, to: "report" });
    if (!run.checked) return;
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

function choice({ out, back, pinned, more }) {
  const did = [out && `left out ${number(out)}`, back && `took back ${number(back)}`,
    pinned && `insisted on ${number(pinned)}`, more && "asked for more"].filter(Boolean).join(", ");
  return did ? did[0].toUpperCase() + did.slice(1) : "Kept the reviewer’s choice";
}

function verdict(run, review, lanes, asks) {
  const out = Object.values(review.rejected).filter(Boolean).length;
  const text = out ? `${run.weak ? "Doubts" : "Threw out"} ${plural(out, "finding")}`
    : lanes.some((lane) => lane.findings?.length) ? "Kept every finding" : "Had no evidence to judge";
  return asks ? `${text}, asked for more` : text;
}

function outcome(run, draft) {
  const did = run.doubts.length ? `Doubts ${plural(run.doubts.length, "statement")}`
    : draft.count ? `Checked ${plural(draft.count, "statement")}` : "Nothing to check";
  return run.corrected.length ? `${did}, put ${number(run.corrected.length)} right` : did;
}

/** What the fact checker is doing, as far as the page has heard. */
function comparing(run, count) {
  const { passed, doubted } = checking(run);
  return count && doubted && passed + doubted >= count ? `Putting ${plural(doubted, "statement")} right` : `Checking ${plural(count, "statement")}`;
}

/** The run in a few words, for the status line and the tab's title. */
export function headline(run) {
  if (run.status === "stopped") return "Stopped";
  if (run.status === "queued") return "In line";
  if (run.status === "failed") return "Stopped by a problem";
  if (run.status === "done") return "Report ready";
  if (run.status === "waiting") return `Your turn: ${waitsFor(run) === "plan" ? "check the plan" : "choose the evidence"}`;
  if (run.approved && !run.rounds.length) return "Starting the research";
  const now = stages(run).find((stage) => stage.state !== "done");
  return {
    plan: () => (run.plans ? "Planning again" : "Planning"),
    round: () => (run.hurried ? "Finishing the step at hand"
      : `Researching${now.round > 1 ? " further" : ""}, ${now.finished} of ${now.lanes.length} done`),
    review: () => "Reviewing the evidence",
    judge: () => (now.cases.length ? "Settling disagreements" : "Comparing the sources"),
    you: () => "Passing on your choice",
    write: () => (run.drafts.at(-1)?.problems || run.drafts.length > 1 ? "Correcting the draft" : "Writing the report"),
    check: () => comparing(run, now.draft.count),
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
  const reused = run.branch?.reused.length ?? 0, sent = lanes.length - reused;
  return (reused ? `This version reuses the research on ${plural(reused, "question")}. ` : "")
    + (sent ? `${plural(sent, reused ? "new researcher" : "researcher")} made `
      + `${plural(count("searching"), "search", "searches")} and opened ${plural(count("reading"), "page")}. ` : "")
    + `${plural(good, "quote")} ${run.weak ? "came back" : "passed the checks"}`
    + (out ? ` and ${number(out)} ${out === 1 ? "was" : "were"} left out.` : ".")
    + (run.weak ? ` The reviewer found ${good === 1 ? "it" : "them"} weak.` : "");
}
