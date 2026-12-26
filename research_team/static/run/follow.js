/** Asking about a finished report: from its evidence, or with new research. Asking about words in it is ask.js. */

import { act, el, onEnter } from "../dom.js";
import { RECORDED } from "../edition.js";
import { duration } from "../format.js";
import { icon, sign } from "../icons.js";
import { start } from "../runs.js";
import { ask } from "./ask.js";
import { openQuestions } from "./questions.js";
import { doubtList, prose, unmarked } from "./report.js";

let form = null, prepared = {};

/** Have this question stand in the form, the next time that the page of this run is opened. */
export const prepare = (id, question) => { prepared = { id, question }; };

export function follow(run, view) {
  if (run.status !== "done" || !run.sources.length || (RECORDED && !run.answers.length)) return null;
  const key = `follow-${run.id}`;
  if (form?.dataset.key !== key) form = build(run, view, key);
  if (prepared.id === run.id) {
    form.querySelector("textarea").value = prepared.question;
    prepared = {};
  }
  return [
    el("h2", {}, RECORDED ? "Asked about it" : "Ask about this report"),
    run.answers.map((answer, i) => {
      // An answer may use sources that the report does not.
      const scope = `answer-${i}`, { doubts = [], sources = run.sources } = answer;
      const rows = prose(run, view, scope, answer.text, { doubts, sources });
      return el("section", { class: "answer", id: scope, tabindex: "-1", "data-key": scope },
        el("h3", { dir: "auto" }, answer.question),
        answer.about && el("p", { class: "passage", dir: "auto" }, answer.about),
        el("div", { class: "prose" }, rows), doubtList(unmarked(scope, doubts, rows)));
    }),
    run.asking && el("section", { class: "answer", "data-key": "asking" },
      el("h3", { dir: "auto" }, run.asking.question),
      run.asking.about && el("p", { class: "passage", dir: "auto" }, run.asking.about),
      el("div", { class: "going" }, sign("write", "live"),
        el("p", {}, "Looking through what the team has read for this report. ",
          el("time", { "data-since": run.asking.since }, duration(0))))),
    !RECORDED && form,
  ];
}

function build(run, view, key) {
  const error = el("p", { class: "error", role: "alert" });
  const field = el("textarea", { id: "follow-up", rows: 2, minlength: 3, maxlength: 1000, required: true, dir: "auto" });
  const answer = el("button", { class: "primary" }, icon("ask"), "Answer from this evidence");
  const research = el("button", { type: "button" }, icon("plan"), "Start new research");
  field.onkeydown = onEnter(() => form.requestSubmit());
  research.onclick = () => act(research, error, async () => {
    if (field.reportValidity()) await start({ ...run.options, question: field.value, follows: run.id });
  });

  return el("form", { "data-key": key, onsubmit: (event) => {
    event.preventDefault();
    act(answer, error, async () => {
      const question = field.value;
      await ask(run, view, question);
      if (field.value === question) field.value = "";
    });
  } },
  openQuestions(run, (question) => {
    field.value = question;
    field.focus();
  }),
  el("label", { for: "follow-up" }, "Your question"),
  field,
  el("div", { class: "actions" }, answer, research),
  el("p", { class: "quiet-text" },
    "An answer comes from what the team has read for this report. New research starts another search that knows about it. "
      + "You can also mark words in the report and ask about them."),
  error);
}
