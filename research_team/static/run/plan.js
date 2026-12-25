/** Checking the plan: change a question, drop one, add one, or ask for another plan. */

import { post } from "../api.js";
import { act, el, onEnter } from "../dom.js";
import { memories } from "./work.js";

const MOST = 8; // the server takes no more
let form = null;

/** The form keeps itself up to date, so what you type is never touched. */
export function plan(run, view) {
  if (run.status !== "waiting") return null;
  const key = `plan-${run.id}-${run.plans}`;
  if (form?.dataset.key !== key) form = build(run, view, key);
  return [
    el("h2", {}, "Check the plan"),
    el("p", {}, "Each question goes to its own researcher. Change them as you like."),
    memories(run),
    form,
  ];
}

function build(run, view, key) {
  const error = el("p", { class: "error", role: "alert" });
  const list = el("ol", { class: "plan" });
  const start = el("button", { class: "primary" }, "Start research");
  const again = el("button", { type: "button" }, "Plan again");
  const feedback = el("input", { id: "feedback", maxlength: 1000, autocomplete: "off",
    placeholder: "Focus on Europe since 2020" });
  const add = el("button", { type: "button", class: "quiet" }, "Add a question");

  add.onclick = () => {
    const item = question(list.childElementCount + 1, "", "Your own question");
    list.append(item);
    item.querySelector("textarea").focus();
    add.hidden = list.childElementCount >= MOST;
  };
  run.plan.forEach(({ question: text, why }, i) => list.append(question(i + 1, text, why)));
  add.hidden = list.childElementCount >= MOST;

  /** Send a decision. Once the server has taken it, this form goes away. */
  const decide = (button, body, approved) => act(button, error, async () => {
    const decision = body();
    run.approved = approved;
    await post(`runs/${run.id}/plan`, decision);
    // The stream says the same, and may have said more by now.
    if (run.status === "waiting") run.status = "running";
    view.draw();
  });
  const approve = () => {
    const questions = [...list.children].filter((item) => !item.classList.contains("dropped"))
      .map((item) => item.querySelector("textarea").value.replace(/\s+/g, " ").trim()).filter(Boolean);
    if (!questions.length) throw new Error("Keep at least one question.");
    if (questions.some((text) => text.length < 3)) throw new Error("Write each question out: at least 3 letters.");
    return { action: "approve", questions };
  };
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
  list, add,
  el("div", { class: "actions" }, start),
  error,
  el("div", { class: "revise" },
    el("label", { for: "feedback" }, "Or say what to change and get another plan"),
    el("div", { class: "join" }, feedback, again)));
}

function question(n, text, why) {
  const field = el("textarea", { rows: Math.ceil(text.length / 60) || 1, maxlength: 1000, dir: "auto",
    "aria-label": `Question ${n}` }, text);
  const drop = el("button", { type: "button", class: "quiet", "aria-label": `Drop question ${n}` }, "Drop");
  const item = el("li", { class: "row" },
    el("div", { class: "question" }, field, drop), el("p", { class: "side", dir: "auto" }, why));
  field.oninput = () => item.classList.toggle("edited", field.value !== text);
  field.onkeydown = onEnter(() => {}); // a question is one line, however it wraps
  drop.onclick = () => {
    const dropped = item.classList.toggle("dropped");
    field.readOnly = dropped;
    drop.textContent = dropped ? "Put back" : "Drop";
    drop.ariaLabel = `${drop.textContent} question ${n}`;
  };
  return item;
}
