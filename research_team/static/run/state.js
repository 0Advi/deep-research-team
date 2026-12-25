/** One run, rebuilt from its event log. This is plain data: nothing here touches the page.
 *
 *  To handle a new kind of event, add a function with its name to `reducers`. It gets the run, the
 *  event, and the time the event happened, if known. Kinds without a function are ignored. */

export function blank({ id, question, model, created, status }) {
  return {
    id, question, model, created, status,
    error: "",
    memories: [], // earlier reports the planner looked at
    plan: null, // the questions that wait, or waited, for approval
    plans: 0, // how many plans there have been
    approved: false, // the reader approved the plan just now. The log does not say that.
    rounds: [], // [{ questions, review: { assessment, rejected, gaps } }]
    lanes: {}, // question id -> { steps: [{ stage, detail, at }], findings, note }
    rejected: {}, // finding id -> the reviewer's reason
    drafts: [], // [{ count, problems }]: statements checked, and what the fact checker objected to
    text: "", // the draft as far as it is written
    before: "", // the draft that it replaces
    sources: [],
    report: null,
    warnings: [],
    doubts: [], // [{ statement, reason }]
    answers: [], // [{ question, text, doubts }]
    tokens: 0,
    seconds: 0, // of finished work
    since: null, // when the present stretch of work began, if known
    events: 0, // how many events of the log are in here
    offline: false, // the stream is gone for the moment
    cut: false, // the server went down in the middle of the work
    asking: null, // { question, since }: the follow-up question that is being answered
  };
}

export const reducers = {
  status(run, { status, error }, at) {
    const first = !run.seconds && !run.plans && !run.rounds.length;
    run.status = status;
    run.error = error ?? "";
    run.since = status === "running" ? at ?? (first ? Date.parse(run.created) : null) : null;
    if (status !== "running") return;
    for (const lane of Object.values(run.lanes)) {
      // A researcher that was cut off starts over.
      if (!lane.findings && lane.steps.length) lane.steps.push({ stage: "restarted", detail: "", at });
    }
  },
  memories(run, { items }) {
    run.memories = items;
  },
  approval(run, { questions }) {
    run.plan = questions;
    run.plans += 1;
  },
  round(run, { round, questions }) {
    run.rounds[round - 1] = { questions, review: null };
    for (const { id } of questions) run.lanes[id] = { steps: [], findings: null, note: "" };
  },
  progress(run, { id, stage, detail }, at) {
    run.lanes[id]?.steps.push({ stage, detail: detail ?? "", at });
  },
  findings(run, { id, findings, note }) {
    Object.assign(run.lanes[id] ?? {}, { findings, note: note ?? "" });
  },
  review(run, { round, assessment, rejected, gaps }) {
    if (run.rounds[round - 1]) run.rounds[round - 1].review = { assessment, rejected, gaps };
    Object.assign(run.rejected, rejected);
  },
  draft_start(run, { sources }) {
    // Without objections to the last draft, this is the same draft again, after a stop or an error.
    if (run.drafts.length && !run.drafts.at(-1).problems) run.drafts.pop();
    run.drafts.push({ count: 0, problems: null });
    run.before = run.text || run.before;
    run.text = "";
    run.sources = sources;
  },
  draft(run, { text, replace }) {
    run.text = replace ? text : run.text + text;
  },
  fact_check(run, { count }) {
    if (run.drafts.length) run.drafts.at(-1).count = count;
  },
  rewrite(run, { problems }) {
    if (run.drafts.length) run.drafts.at(-1).problems = problems;
  },
  report(run, { report, sources, warnings, doubts }) {
    Object.assign(run, { report, sources, warnings: warnings ?? [], doubts: doubts ?? [] });
    run.text = run.before = "";
  },
  answer(run, answer) {
    run.answers.push(answer);
  },
  usage(run, { input, output, seconds }) {
    run.tokens += input + output;
    run.seconds += seconds ?? 0;
    run.since = null;
  },
};

/** How a researcher is doing: "todo", "live", "paused", "failed" or "done". */
export function laneState(run, lane) {
  if (lane.findings) return "done";
  if (!lane.steps.length) return "todo";
  if (lane.steps.at(-1).stage === "failed") return "failed";
  return run.status === "running" ? "live" : "paused";
}

/** Why a finding was thrown out, or "" if it was kept. */
export const thrownOut = (run, finding) =>
  !finding.verified ? "The quote is not in the source" : run.rejected[finding.id] ?? "";

export const kept = (run, lane) => (lane.findings ?? []).filter((f) => !thrownOut(run, f)).length;

/** Seconds of work so far, or null if this page can't know: the log holds no times. */
export function worked(run, now = Date.now()) {
  if (run.status === "running" && !run.since) return null;
  return run.seconds + (run.since ? (now - run.since) / 1000 : 0);
}
