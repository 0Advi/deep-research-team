/** The top of the first page: asking a question, and the line of everyone who will work on it. */

import { $, act, el, onEnter, patch, setText } from "./dom.js";
import { icon } from "./icons.js";
import { glide } from "./motion.js";
import * as runs from "./runs.js";
import { extras } from "./run/questions.js";
import { route, thread } from "./run/thread.js";

const EXAMPLES = [
  "Do heat pumps save money in cold climates?",
  "What does the evidence say about a four-day working week?",
  "How do cities reduce traffic without hurting local shops?",
];
const WIDE = matchMedia("(min-width: 60em)"); // where the line of the team can lie down

/** Everyone who can work on a question. Those whom the options leave out are `off`. Pointing at an option
 *  marks its stop on the line, and the other way round (kin.js: "stop-" and the id). */
export const team = ({ auto_approve, choose_evidence, settle_disagreements }) => [
  { id: "plan", kind: "plan", name: "Planner", note: "Splits your question into smaller ones" },
  { id: "you", kind: "you", name: "You", note: "Check the plan, or change it", off: Boolean(auto_approve) },
  { id: "round", kind: "round", name: "Researchers", note: "Search and read at the same time, one for each question",
    lanes: Array(4).fill(null) },
  { id: "review", kind: "review", name: "Reviewer", note: "Throws out weak evidence and may ask for more" },
  { id: "judge", kind: "judge", name: "Judge", note: "Finds sources that disagree, has them looked into, and decides",
    off: !settle_disagreements },
  { id: "choose", kind: "you", name: "You", note: "Choose what the report may use", off: !choose_evidence },
  { id: "write", kind: "write", name: "Writer", note: "Drafts the report" },
  { id: "check", kind: "check", name: "Fact checker", note: "Compares each statement with its quotes" },
  { id: "report", kind: "report", name: "Report", note: "Every claim opens the words behind it" },
];

let sent = false; // the question in the field has become a run

/** The field, if the question in it has just become a run. The page of that run takes it over. */
export const asked = () => (sent ? $("question") : null);

/** Make room for the next question. */
export function nextQuestion() {
  if (!sent) return;
  sent = false;
  $("question").value = "";
  size();
}

/** A long question is set in smaller letters. */
function size() {
  const { length } = $("question").value;
  $("question").dataset.size = length < 90 ? "large" : length < 220 ? "medium" : "small";
  setText($("left"), length > 800 ? `${1000 - length} characters left` : "");
}

export function startHome(info) {
  $("demo-note").hidden = info.provider !== "demo";
  patch($("examples"), el("p", {}, "Or try one of these:"), el("ul", {}, EXAMPLES.map((text) =>
    el("li", {}, el("button", { type: "button", onclick: () => {
      $("question").value = text;
      size();
      $("question").focus();
    } }, text)))));

  const optional = extras();
  $("options").append(...optional.nodes);
  const options = () => ({ auto_approve: $("auto").checked, ...optional.values() });

  const show = () => {
    const stages = team(options()), auto = $("auto").checked, line = $("team");
    patch($("start"), icon(auto ? "go" : "plan"), auto ? "Start the research" : "Plan the research");
    line.className = WIDE.matches ? "route" : "thread";
    // Lying down, the line keeps a place for everyone, a small one for those who are left out.
    line.style.setProperty("--places", stages.map(({ off }) => `minmax(0, ${off ? 0.3 : 1}fr)`).join(" "));
    if (WIDE.matches) patch(line, route(stages));
    else glide(line, () => patch(line, thread(null, stages.filter(({ off }) => !off))));
  };
  WIDE.onchange = show;
  // The line draws itself, but only once.
  $("team").dataset.draw = "";
  $("team").onanimationend = ({ target }) => { delete target.dataset.draw; };
  $("team").addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    const stops = [...$("team").querySelectorAll(".stop")];
    if (!step || !stops.includes(event.target)) return;
    event.preventDefault();
    stops.at((stops.indexOf(event.target) + step) % stops.length).focus();
  });
  // What somebody does may lie over other things, so it can be sent away.
  addEventListener("keydown", ({ key }) => { if (key === "Escape") $("team").classList.add("hushed"); });
  for (const back of ["pointerover", "focusin"]) $("team").addEventListener(back, () => $("team").classList.remove("hushed"));
  $("question").oninput = size;
  $("question").parentNode.dataset.example = $("question").placeholder;
  $("options").onchange = show;
  size(); // a browser may bring back what was filled in before a reload
  show();
  $("question").onkeydown = onEnter(() => $("ask").requestSubmit());
  $("ask").onsubmit = (event) => {
    event.preventDefault();
    act($("start"), $("ask-error"), async () => {
      await runs.start({ question: $("question").value, ...options() });
      sent = true;
    });
  };
}
