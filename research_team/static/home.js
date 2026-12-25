/** The first page: asking a question, and everything asked before. */

import { $, act, el, onEnter, patch, setText } from "./dom.js";
import { duration, when } from "./format.js";
import * as runs from "./runs.js";
import { extras } from "./run/questions.js";
import { gutter, thread } from "./run/thread.js";

const EXAMPLES = [
  "Do heat pumps save money in cold climates?",
  "What does the evidence say about a four-day working week?",
  "How do cities reduce traffic without hurting local shops?",
];
const STATUS = {
  plan: "Plan ready to check",
  evidence: "Evidence ready to choose from",
  running: "Working",
  stopped: "Stopped",
  failed: "Stopped by a problem",
  done: "Report ready",
};
const FEW = 6; // up to here, looking is quicker than searching

/** What happens to a question, with the steps that the reader ticked. */
const team = ({ auto_approve, choose_evidence, settle_disagreements }) => [
  { id: "plan", kind: "plan", name: "Planner", note: "Splits your question into smaller ones" },
  !auto_approve && { id: "you", kind: "you", name: "You", note: "Check the plan, or change it" },
  { id: "round", kind: "round", name: "Researchers", note: "Search and read at the same time, one for each question",
    lanes: Array(4).fill(null) },
  { id: "review", kind: "review", name: "Reviewer", note: "Throws out weak evidence and may ask for more" },
  settle_disagreements && { id: "judge", kind: "judge", name: "Judge", note: "Finds sources that disagree, has them looked into, and decides" },
  choose_evidence && { id: "choose", kind: "you", name: "You", note: "Choose what the report may use" },
  { id: "write", kind: "write", name: "Writer", note: "Drafts the report" },
  { id: "check", kind: "check", name: "Fact checker", note: "Compares each statement with its quotes" },
  { id: "report", kind: "report", name: "Report", note: "Every claim opens the words behind it" },
].filter(Boolean).map((stage) => ({ ...stage, state: "todo" }));

/** Runs that wait for you come first, then those at work, then the rest by date. */
const urgent = ({ status }) => (status === "waiting" ? 0 : status === "running" ? 1 : 2);

export function drawRuns() {
  const list = runs.all();
  const wanted = $("find").value.toLowerCase().split(/\s+/).filter(Boolean);
  const found = list.filter((run) => wanted.every((word) => run.question.toLowerCase().includes(word)))
    .sort((a, b) => urgent(a) - urgent(b) || Date.parse(b.created) - Date.parse(a.created));

  const waiting = list.filter((run) => run.status === "waiting").length;
  $("waiting").hidden = !waiting;
  setText($("waiting-count"), String(waiting));

  $("find-box").hidden = list.length <= FEW;
  $("examples").hidden = list.length > 0;
  patch($("runs"), found.map((run) => el("li", { "data-key": run.id },
    el("a", { href: `#${run.id}`, class: run.status },
      el("span", { class: "question", dir: "auto" }, run.question),
      el("span", { class: "status" }, run.branch_of && "New version. ", STATUS[runs.stateOf(run)] ?? run.status,
        run.status === "running" && [", ", el("time", { "data-since": Date.parse(run.created), "data-short": true },
          duration((Date.now() - Date.parse(run.created)) / 1000))]),
      el("time", { datetime: run.created }, when(run.created))))));
  setText($("runs-note"), !list.length ? "Questions you ask are listed here, with their reports."
    : !found.length ? "No question has these words." : "");
}

export function startHome(info) {
  $("demo-note").hidden = info.provider !== "demo";
  patch($("examples"), el("p", {}, "Or try one of these:"), el("ul", { class: "plain" }, EXAMPLES.map((text) =>
    el("li", {}, el("button", { type: "button", class: "quiet", onclick: () => {
      $("question").value = text;
      size();
      $("question").focus();
    } }, text)))));

  const optional = extras();
  $("options").append(...optional.nodes);
  const options = () => ({ auto_approve: $("auto").checked, ...optional.values() });

  // A browser may bring back what was filled in before a reload, so both also run at the start.
  const size = () => {
    const { length } = $("question").value;
    $("question").dataset.size = length < 90 ? "large" : length < 220 ? "medium" : "small";
    setText($("left"), length > 800 ? `${1000 - length} characters left` : "");
  };
  const show = () => {
    const stages = team(options());
    setText($("start"), $("auto").checked ? "Start the research" : "Plan the research");
    $("team").style.setProperty("--gutter", `${gutter(stages)}px`);
    patch($("team"), thread(null, stages));
  };
  $("question").oninput = size;
  $("question").parentNode.dataset.example = $("question").placeholder;
  $("options").onchange = show;
  size();
  show();
  $("question").onkeydown = onEnter(() => $("ask").requestSubmit());
  $("ask").onsubmit = (event) => {
    event.preventDefault();
    act($("start"), $("ask-error"), async () => {
      await runs.start({ question: $("question").value, ...options() });
      $("question").value = "";
      size();
    });
  };
  $("find").oninput = drawRuns;
  runs.watch(drawRuns);
}
