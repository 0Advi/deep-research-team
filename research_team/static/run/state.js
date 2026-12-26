/** One run, rebuilt from its event log. This is plain data: nothing here touches the page.
 *
 *  To handle a new kind of event, add a function with its name to `reducers`. It gets the run, the
 *  event, and the time the event happened: logs of older versions hold none. Kinds without a
 *  function are ignored. */

/** The reason for a finding that the reader left out, as the server says it (choices.py). */
export const LEFT_OUT = "You left this out";

export function blank({ id, question, model, created, status, branch_of }) {
  return {
    id, question, model, created, status,
    from: branch_of ?? null, // the run that this one is a new version of
    branch: null, // { reused, added }: ids of questions, in a new version
    earlier: [], // the models it worked with before it was continued with another one
    options: {}, // { choose_evidence, settle_disagreements, follows, depth, look }: what was asked for with it
    error: "",
    memories: [], // earlier reports the planner looked at
    plan: null, // the questions that wait, or waited, for approval
    plans: 0, // how many plans there have been
    lanesPlanned: null, // how many questions the reader has left in a plan that waits, if they changed that
    approved: false, // the reader approved the plan just now. The log does not say that.
    // [{ questions, review: { assessment, rejected, gaps }, cases, asked, chosen }]: `cases` are the
    // disagreements known by then, `asked` and `chosen` tell of the reader's choice of evidence.
    rounds: [],
    // question id -> { steps: [{ stage, detail, at }], hints: [{ quote, url, title }], findings, note, back }. `hints`
    // are sentences that look good while a researcher still weighs others. The log doesn't keep them. `back` tells
    // who came back first.
    lanes: {},
    rejected: {}, // finding id -> the reviewer's reason, or LEFT_OUT, or null if it was taken back
    weak: false, // the report uses what the reviewer threw out, because there was nothing better
    pinned: [], // ids of the findings that the reader insisted on
    asked: null, // the evidence that waits, or waited, for a choice: { sources, rejected, pinned }
    asks: 0, // how many times it did
    disagreements: [], // [{ about, sides: [{ claim, quote, url, title, n }], verdict, reason }]
    drafts: [], // [{ count, problems }]: statements checked, and what the fact checker objected to
    // Place of a statement in the draft -> { statement, passed }, as the fact checker goes. Not in the log either
    verdicts: new Map(),
    repaired: false, // doubted statements were put right, and the report is about to come
    text: "", // the draft as far as it is written
    before: "", // the draft that it replaces
    sources: [],
    independent: null, // how many of them are not copies or parts of another one
    balance: null, // { yes, no, open }: the numbers of the sources on each side, if the question has two
    report: null,
    warnings: [],
    doubts: [], // [{ statement, reason }]
    corrected: [], // [{ before, after, reason }]: statements that were put right after the fact check
    checked: true, // whether there is a fact checker: the first reports were made without one
    answers: [], // [{ question, about, text, doubts, sources }]
    tokens: 0,
    seconds: 0, // of finished work
    since: null, // when the present stretch of work began, if known
    events: 0, // how many events of the log are in here
    log: [], // these events, to play them back (replay.js)
    offline: false, // the stream is gone for the moment
    cut: false, // the server went down in the middle of the work
    hurried: false, // the reader wants the report now, from what is there
    again: null, // the run whose question this one looks at again
    changes: null, // { since, new, gone, same, answer }: what is different from its report
    checkedAgain: null, // { sources, at }: how the pages behind the quotes were found when they were opened again
    asking: null, // { question, about, since }: the follow-up question that is being answered
    guarded: [], // [{ url, title, orders: [{ why, said }] }]: pages that tried to tell an AI what to do
    without: new Set(), // numbers of the sources that the reader has taken away in the drawing (map.js)
    steps: null, // the recording of every step, once it was looked up (trace.js), and the id of the one that is open
    step: "",
    kept: null, // numbers of the sources whose pages can be read here (reader.js)
    learned: null, // how many answers there were when that was looked up
  };
}

export const reducers = {
  status(run, { status, error }, at) {
    const first = !run.seconds && !run.plans && !run.rounds.length;
    run.status = status;
    run.error = error ?? "";
    run.since = status === "running" ? at ?? (first ? Date.parse(run.created) : null) : null;
    run.hurried = false; // after a stop, everyone goes on
    if (status !== "running") return;
    for (const lane of Object.values(run.lanes)) {
      // A researcher that was cut off starts over.
      if (!lane.findings && lane.steps.length) lane.steps.push({ stage: "restarted", detail: "", at });
      lane.hints = [];
    }
  },
  changes(run, event) {
    run.changes = event;
  },
  hurry(run) {
    run.hurried = true;
  },
  recheck(run, { sources }, at) {
    run.checkedAgain = { sources, at };
  },
  model(run, { model, before }) {
    run.earlier.push(before);
    run.model = model;
  },
  options(run, { choose_evidence, settle_disagreements, follows, depth, look, again }) {
    run.options = { choose_evidence, settle_disagreements, follows, depth: depth || "normal", look: look ?? {} };
    run.again = again || null;
  },
  branch(run, { reused, added, rejected }) {
    run.branch = { reused, added };
    Object.assign(run.rejected, rejected);
  },
  memories(run, { items }) {
    run.memories = items;
  },
  approval(run, { questions }) {
    run.plan = questions;
    run.plans += 1;
    run.lanesPlanned = null;
  },
  round(run, { round, questions }) {
    run.rounds[round - 1] = { questions, review: null };
    for (const { id } of questions) run.lanes[id] = { steps: [], hints: [], findings: null, note: "" };
  },
  progress(run, { id, stage, detail }, at) {
    const steps = run.lanes[id]?.steps ?? [];
    // A page that turned out to be closed was never opened.
    const tried = stage === "unreadable"
      && steps.findLast((step) => step.stage === "reading" && step.detail === detail);
    if (tried) tried.stage = stage;
    else steps.push({ stage, detail: detail ?? "", at });
  },
  judged(run, { id, quote, url, title }) {
    if (quote) run.lanes[id]?.hints.push({ quote, url, title });
  },
  guarded(run, { url, title, orders }) {
    const known = run.guarded.find((page) => page.url === url);
    if (!known) run.guarded.push({ url, title, orders: [...orders] });
    else known.orders.push(...orders.filter(({ said }) => !known.orders.some((other) => other.said === said)));
  },
  findings(run, { id, findings, note }) {
    const back = Object.values(run.lanes).filter((lane) => lane.findings).length;
    Object.assign(run.lanes[id] ?? {}, { findings, note: note ?? "", hints: [], back });
  },
  review(run, { round, assessment, rejected, gaps }) {
    if (run.rounds[round - 1]) run.rounds[round - 1].review = { assessment, rejected, gaps };
    Object.assign(run.rejected, rejected);
  },
  disagreements(run, { items }) {
    run.disagreements = items;
    // Afterwards, the reader's choice may have settled some. That is not what the judge found.
    const round = run.rounds.at(-1);
    if (round && !round.chosen) round.cases = items;
  },
  evidence(run, { sources, rejected, pinned }) {
    run.asked = { sources, rejected, pinned };
    run.asks += 1;
    run.rounds.at(-1).asked = true;
  },
  evidence_chosen(run, { rejected, pinned, questions }) {
    // What was different before. A new version starts with choices that nobody was asked for here.
    const before = run.asked ?? { rejected: {}, pinned: [] };
    // Several researchers may have found the same quote. For the reader it is one.
    const quotes = new Map(Object.values(run.lanes).flatMap((lane) => lane.findings ?? [])
      .map(({ id, url, quote }) => [id, `${url} ${quote}`]));
    const count = (choice) => new Set(Object.keys(rejected)
      .filter((id) => rejected[id] === choice && before.rejected[id] !== choice)
      .map((id) => quotes.get(id))).size;
    run.rounds.at(-1).chosen = {
      out: count(LEFT_OUT), back: count(null), more: questions.length,
      pinned: pinned.filter((id) => !before.pinned.includes(id)).length,
    };
    Object.assign(run.rejected, rejected);
    run.pinned = pinned;
  },
  draft_start(run, { sources, balance }) {
    // Without objections to the last draft, this is the same draft again, after a stop or an error.
    if (run.drafts.length && !run.drafts.at(-1).problems) run.drafts.pop();
    run.drafts.push({ count: 0, problems: null });
    run.before = run.text || run.before;
    run.text = "";
    run.sources = sources;
    run.balance = balance ?? null;
    run.verdicts = new Map();
    run.weak = sources.some(({ evidence }) => evidence.some(({ id }) => run.rejected[id]));
  },
  draft(run, { text, replace }) {
    run.text = replace ? text : run.text + text;
  },
  fact_check(run, { count }) {
    if (run.drafts.length) run.drafts.at(-1).count = count;
    run.verdicts = new Map();
  },
  checked(run, { n, statement, sure }) {
    run.verdicts.set(n, { statement, passed: sure >= 0.5 });
  },
  repair(run) {
    run.repaired = true;
  },
  rewrite(run, { problems }) {
    if (run.drafts.length) run.drafts.at(-1).problems = problems;
  },
  report(run, { report, sources, independent, warnings, doubts, disagreements, balance, corrected }) {
    Object.assign(run, { report, sources, independent: independent ?? null,
      warnings: warnings ?? [], doubts: doubts ?? [], checked: Boolean(doubts),
      disagreements: disagreements ?? [], balance: balance ?? null, corrected: corrected ?? [] });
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

/** What a waiting run needs a decision on: "plan", "evidence", or "" if it doesn't wait. */
export const waitsFor = (run) =>
  run.status !== "waiting" ? "" : run.rounds.length ? "evidence" : "plan";

/** How a researcher is doing: "todo", "live", "paused", "failed" or "done". */
export function laneState(run, lane) {
  if (lane.findings) return "done";
  if (!lane.steps.length) return "todo";
  if (lane.steps.at(-1).stage === "failed") return "failed";
  return run.status === "running" ? "live" : "paused";
}

/** Why the report can't use a finding, or "" if it can. */
export function thrownOut(run, finding) {
  if (!finding.verified) return "The quote is not in the source";
  const why = run.rejected[finding.id] ?? "";
  return run.weak && why !== LEFT_OUT ? "" : why;
}

export const kept = (run, lane) => (lane.findings ?? []).filter((f) => !thrownOut(run, f)).length;

/** How far the fact checker is with a draft: { count, passed, doubted }, as far as this page has heard. */
export function checking(run) {
  const passed = [...run.verdicts.values()].filter((verdict) => verdict.passed).length;
  return { count: run.drafts.at(-1)?.count ?? 0, passed, doubted: run.verdicts.size - passed };
}

/** Seconds of work so far, or null if the log doesn't tell. */
export function worked(run, now = Date.now()) {
  if (run.status === "running" && !run.since) return null;
  return run.seconds + (run.since ? (now - run.since) / 1000 : 0);
}
