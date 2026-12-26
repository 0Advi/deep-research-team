/** Checking the plan: change a question, drop one, add one, or ask for another plan. */

import { post } from "../api.js";
import { act, el, onEnter } from "../dom.js";
import { icon } from "../icons.js";
import { before } from "./forecast.js";
import { editor } from "./questions.js";
import { waitsFor } from "./state.js";
import { memories } from "./work.js";

const MOST = 8; // the server takes no more
let form = null;

/** The form keeps itself up to date, so what you type is never touched. */
export function plan(run, view) {
  if (waitsFor(run) !== "plan") return null;
  const key = `plan-${run.id}-${run.plans}`;
  if (form?.dataset.key !== key) form = build(run, view, key);
  return [
    el("h2", {}, "Check the plan"),
    el("p", {}, "Each question goes to its own researcher. Change them as you like."),
    el("p", { class: "quiet-text", "data-key": "takes" }, before(run)),
    memories(run),
    form,
  ];
}

function build(run, view, key) {
  const error = el("p", { class: "error", role: "alert" });
  const questions = editor(run.plan, MOST, undefined, (left) => {
    run.lanesPlanned = left; // the line beside it has a lane for each
    view.draw();
  });
  const start = el("button", { class: "primary" }, icon("go"), "Start research");
  const again = el("button", { type: "button" }, icon("again"), "Plan again");
  const feedback = el("input", { id: "feedback", maxlength: 1000, autocomplete: "off",
    placeholder: "Focus on Europe since 2020" });

  /** Send a decision. Once the server has taken it, this form goes away. */
  const decide = (button, body, approved) => act(button, error, async () => {
    const decision = body();
    run.approved = approved;
    await post(`runs/${run.id}/plan`, decision);
    // The stream says the same, and may have said more by now.
    if (run.status === "waiting") run.status = "running";
    view.draw();
  });
  const approve = () => ({ action: "approve", questions: questions.values() });
  const revise = () => {
    if (!feedback.value.trim()) {
      feedback.focus();
      throw new Error("Say what to change, then plan again.");
    }
    return { action: "revise", feedback: feedback.value };
  };
  again.onclick = () => decide(again, revise, false);
  feedback.onkeydown = onEnter(() => again.click()); // and not "Start research"

  return el("form", { "data-key": key, onsubmit: (event) => {
    event.preventDefault();
    decide(start, approve, true);
  } },
  questions.nodes,
  el("div", { class: "actions" }, start),
  error,
  el("div", { class: "revise" },
    el("label", { for: "feedback" }, "Or say what to change and get another plan"),
    el("div", { class: "join" }, feedback, again)));
}
