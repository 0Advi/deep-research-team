/** The top of the first page: asking a question, and the line of everyone who will work on it. */

import { $, act, el, onEnter, patch, say, setText } from "./dom.js";
import { number, plural, when } from "./format.js";
import { icon } from "./icons.js";
import * as models from "./models.js";
import { glide } from "./motion.js";
import * as runs from "./runs.js";
import { prepare } from "./run/follow.js";
import { extras } from "./run/questions.js";
import { route, thread } from "./run/thread.js";
import { depth, drawDepth, scope, startScope } from "./scope.js";
import { similar } from "./similar.js";

const EXAMPLES = [
  "Do heat pumps save money in cold climates?",
  "What does the evidence say about a four-day working week?",
  "How do cities reduce traffic without hurting local shops?",
];
const WIDE = matchMedia("(min-width: 60em)"); // where the line of the team can lie down
const PAUSE = 400; // ms after the last letter

/** Everyone who can work on a question. Those whom the options leave out are `off`. Pointing at an option
 *  marks its stop on the line, and the other way round (kin.js: "stop-" and the id). */
export const team = ({ auto_approve, choose_evidence, settle_disagreements, depth: chosen }) => [
  { id: "plan", kind: "plan", name: "Planner", note: "Splits your question into smaller ones", off: chosen === "quick" },
  { id: "you", kind: "you", name: "You", note: "Check the plan, or change it", off: Boolean(auto_approve) },
  { id: "round", kind: "round", name: chosen === "quick" ? "Researcher" : "Researchers",
    note: chosen === "quick" ? "Takes your question as it is, and searches once" : "Search and read at the same time, one for each question",
    lanes: Array(chosen === "quick" ? 1 : 4).fill(null) },
  { id: "review", kind: "review", name: "Reviewer", note: "Throws out weak evidence and may ask for more", off: chosen === "quick" },
  { id: "judge", kind: "judge", name: "Judge", note: "Finds sources that disagree, has them looked into, and decides",
    off: !settle_disagreements },
  { id: "choose", kind: "you", name: "You", note: "Choose what the report may use", off: !choose_evidence },
  { id: "write", kind: "write", name: "Writer", note: "Drafts the report" },
  { id: "check", kind: "check", name: "Fact checker", note: "Compares each statement with its quotes" },
  { id: "report", kind: "report", name: "Report", note: "Every claim opens the words behind it" },
];

let sent = false; // the question in the field has become a run
let model = ""; // for the next question only, if it is not to be the usual one

/** The field, if the question in it has just become a run. The page of that run takes it over. */
export const asked = () => (sent ? $("question") : null);

/** Make room for the next question. */
export function nextQuestion() {
  if (!sent) return;
  sent = false;
  $("question").value = "";
  size();
  recall();
  model = "";
  models.watch(withModel);
}

/** Show which model the question goes to, and how long that takes. */
function withModel({ team }) {
  models.fill($("model"), model || team);
  const id = $("model").value, takes = models.pace(id, depth()), usual = models.pace(id);
  setText($("pace"), takes ? `About ${takes}, going by your last reports`
    : usual ? `A normal report takes about ${usual} with it` : "");
  $("demo-note").hidden = !id.startsWith("demo:");
  const reads = models.reads(id);
  $("look-documents").disabled = !reads;
  setText($("look-note"), reads ? "" : "Your documents stay on this computer, so this model can’t read them. You can change that under Models.");
}

/** A long question is set in smaller letters. */
function size() {
  const { length } = $("question").value;
  $("question").dataset.size = length < 90 ? "large" : length < 220 ? "medium" : "small";
  setText($("left"), length > 800 ? `${1000 - length} characters left` : "");
}

/** The questions in a text with one on each line, if it is such a list, or nothing. */
export function several(text) {
  const list = text.split("\n").map((line) => line.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").replace(/\s+/g, " ").trim()).filter(Boolean);
  return list.length > 1 && list.filter((line) => /[?？]$/.test(line)).length > list.length / 2 && list.every((line) => line.length > 2) ? list : [];
}

/** Ask all of them, one after the other. They wait in line, so this is something for the night. */
async function askAll(questions) {
  for (const [i, question] of questions.entries()) {
    await runs.add({ question, model, ...options(), auto_approve: true }).catch((problem) => {
      throw new Error(`${number(i)} of ${plural(questions.length, "question")} asked. ${problem.message}`);
    });
  }
  sent = true;
  nextQuestion();
  await runs.refresh(); // which place each of them has in line is known only now
  say(`${plural(questions.length, "question")} asked. They are worked on one after the other.`);
  location.hash = "research";
}

/** Say if there is a report on something like the question in the field. Asking that report takes a moment, and
 *  not a whole research. If there are several questions, offer to ask each of them. */
function recall() {
  const question = $("question").value.trim(), list = several($("question").value);
  if (list.length) {
    const error = el("p", { class: "error", role: "alert" });
    return patch($("before"), el("div", { "data-key": "several" }, icon("plan"),
      el("p", { class: "which" }, `These are ${plural(list.length, "question")}`),
      el("p", { class: "said" }, "Each gets a report of its own, and nobody has to approve the plans."),
      el("button", { type: "button", onclick: ({ currentTarget }) => act(currentTarget, error, () => askAll(list)) }, icon("go"), "Ask them all"), error));
  }
  const run = question.length > 5 && similar(question, runs.all());
  patch($("before"), run && el("div", { "data-key": run.id }, icon("report"),
    el("p", { class: "which" }, `You may have looked into this ${when(run.created).replace(/^(Today|Yesterday).*/, (_, day) => day.toLowerCase()).replace(/^(?=\d)/, "on ")}: `,
      el("a", { href: `#${run.id}`, dir: "auto" }, run.question)),
    run.brief?.short && el("p", { class: "said", dir: "auto" }, run.brief.short),
    el("a", { class: "button quiet", href: `#${run.id}/follow`, onclick: () => prepare(run.id, question) }, icon("ask"), "Ask that report")));
}

let pause, options = () => ({}); // what was chosen with the question
export function startHome() {
  models.watch(withModel);
  $("model").onchange = () => {
    model = $("model").value;
    models.watch(withModel);
  };
  patch($("examples"), el("p", {}, "Or try one of these:"), el("ul", {}, EXAMPLES.map((text) =>
    el("li", {}, el("button", { type: "button", onclick: () => {
      $("question").value = text;
      $("question").oninput();
      $("question").focus();
    } }, text)))));

  const optional = extras();
  $("options").append(...optional.nodes);
  const settle = $("options").querySelector("[data-kin=stop-judge] input");
  options = () => {
    const chosen = { ...scope(), auto_approve: $("auto").checked, ...optional.values() };
    // A quick look has no plan to approve, and nobody who could settle anything.
    return chosen.depth === "quick" ? { ...chosen, auto_approve: true, settle_disagreements: false } : chosen;
  };

  const show = () => {
    drawDepth();
    models.watch(withModel);
    $("auto").disabled = settle.disabled = depth() === "quick";
    const chosen = options(), stages = team(chosen), auto = chosen.auto_approve, line = $("team");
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
  $("question").oninput = () => {
    size();
    clearTimeout(pause);
    pause = setTimeout(recall, PAUSE);
  };
  $("question").parentNode.dataset.example = $("question").placeholder;
  startScope(show);
  $("options").onchange = show;
  $("question").oninput(); // a browser may bring back what was filled in before a reload
  show();
  $("question").onkeydown = onEnter(() => $("ask").requestSubmit());
  $("ask").onsubmit = (event) => {
    event.preventDefault();
    act($("start"), $("ask-error"), async () => {
      await runs.start({ question: $("question").value, model, ...options() });
      sent = true;
    });
  };
}
