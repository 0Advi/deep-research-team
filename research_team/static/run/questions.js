/** What the forms of a run have in common: questions to edit, questions to pick, steps to tick. */

import { el, onEnter, patch, setText } from "../dom.js";
import { icon } from "../icons.js";

/** A list of questions to change: rewrite one, drop one, add one.
 *
 *  `questions` are [{ question, why }], and `most` fit in the list. `mine` is what the margin says about
 *  one that the reader wrote. `changed` is told how many are left. Returns the nodes, and `values()` to
 *  read them. */
export function editor(questions, most, mine = "Your own question", changed = () => {}) {
  const list = el("ol", { class: "plan" });
  const add = el("button", { type: "button", class: "quiet" }, icon("add"), "Add a question");
  /** Each question that is left has the number of its researcher, and its lane in the line. */
  const count = () => {
    let n = 0;
    for (const item of list.children) {
      const kept = !item.classList.contains("dropped");
      item.dataset.kin = kept ? `lane-${n += 1}` : "";
      const name = kept ? `question ${n}` : "the question that you dropped";
      item.querySelector("textarea").ariaLabel = name[0].toUpperCase() + name.slice(1);
      item.querySelector("button").ariaLabel = `${kept ? "Drop" : "Put back"} ${name}`;
    }
    add.hidden = list.childElementCount >= most;
    return n;
  };
  const append = (text, why) => list.append(entry(text, why, mine, () => changed(count())));
  questions.forEach(({ question, why }) => append(question, why));
  count();
  add.onclick = () => {
    append("", mine);
    changed(count());
    list.lastChild.querySelector("textarea").focus();
  };
  const values = () => {
    const left = [...list.querySelectorAll("li:not(.dropped) textarea")]
      .map((field) => field.value.replace(/\s+/g, " ").trim()).filter(Boolean);
    if (!left.length) throw new Error("Keep at least one question.");
    return whole(left);
  };
  return { nodes: [list, add], values };
}

function entry(text, why, mine, changed) {
  const field = el("textarea", { rows: Math.ceil(text.length / 60) || 1, maxlength: 1000, dir: "auto" }, text);
  const drop = el("button", { type: "button", class: "quiet" }, icon("cross"), "Drop");
  const note = el("p", { class: "side", dir: "auto" }, why);
  const item = el("li", { class: "row" }, el("div", { class: "question" }, field, drop), note);
  field.oninput = () => {
    const edited = item.classList.toggle("edited", field.value !== text);
    setText(note, edited ? mine : why);
  };
  field.onkeydown = onEnter(() => {}); // a question is one line, however it wraps
  drop.onclick = () => {
    const dropped = field.readOnly = item.classList.toggle("dropped");
    patch(drop, icon(dropped ? "undo" : "cross"), dropped ? "Put back" : "Drop");
    changed();
  };
  return item;
}

function whole(questions) {
  if (questions.some((text) => text.length < 3)) throw new Error("Write each question out: at least 3 letters.");
  return questions;
}

/** The questions in a text with one on each line. A list copied from elsewhere may have numbers or dots. */
export const lines = (text) => whole(text.split("\n")
  .map((line) => line.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").replace(/\s+/g, " ").trim()).filter(Boolean));

/** What the reviewer still missed after the last round. These make good next questions. */
export function openQuestions(run, pick) {
  const gaps = run.rounds.at(-1)?.review?.gaps ?? [];
  return gaps.length > 0 && el("div", { class: "gaps" },
    el("p", {}, "The team left these open:"),
    el("ul", {}, gaps.map(({ question }) => el("li", {},
      el("button", { type: "button", class: "quiet", dir: "auto", onclick: () => pick(question) }, icon("add"), question)))));
}

/** Each with the stop it adds to the line on the first page (home.js). */
const EXTRAS = {
  choose_evidence: ["Let me choose the evidence before the report is written", "choose"],
  settle_disagreements: ["Look into disagreements between sources, which takes longer", "judge"],
};

/** The steps that a run only has if you want them, as boxes to tick. `chosen` are ticked already. */
export function extras(chosen = {}) {
  const boxes = Object.keys(EXTRAS).map((name) => [name, el("input", { type: "checkbox", checked: chosen[name] })]);
  return {
    nodes: boxes.map(([name, box]) => {
      const [text, stop] = EXTRAS[name];
      return el("label", { class: "check", "data-kin": `stop-${stop}` }, box, ` ${text}`);
    }),
    values: () => Object.fromEntries(boxes.map(([name, box]) => [name, box.checked])),
  };
}
