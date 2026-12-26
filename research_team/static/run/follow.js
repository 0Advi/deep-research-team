/** Asking about a finished report: from its evidence, or with new research. */

import { post } from "../api.js";
import { act, el, onEnter } from "../dom.js";
import { duration } from "../format.js";
import { icon, sign } from "../icons.js";
import { tell } from "../notify.js";
import { start } from "../runs.js";
import { openQuestions } from "./questions.js";
import { doubtList, prose, unmarked } from "./report.js";

let form = null, prepared = {};

/** Have this question stand in the form, the next time that the page of this run is opened. */
export const prepare = (id, question) => { prepared = { id, question }; };

export function follow(run, view) {
  if (run.status !== "done" || !run.sources.length) return null;
  const key = `follow-${run.id}`;
  if (form?.dataset.key !== key) form = build(run, view, key);
  if (prepared.id === run.id) {
    form.querySelector("textarea").value = prepared.question;
    prepared = {};
  }
  return [
    el("h2", {}, "Ask about this report"),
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
      el("div", { class: "going" }, sign("write", "live"),
        el("p", {}, "Reading the evidence. A local model can take several minutes. ",
          el("time", { "data-since": run.asking.since }, duration(0))))),
    form,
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

  async function ask() {
    const question = field.value;
    run.asking = { question, since: Date.now() };
    view.draw();
    try {
      const answer = await post(`runs/${run.id}/ask`, { question });
      run.answers.push(answer); // a list that may be a new one by now, if you left and came back
      if (field.value === question) field.value = "";
    } finally {
      run.asking = null;
      view.draw();
    }
    tell(run, "The answer is ready", question, `answer-${run.answers.length - 1}`);
  }

  return el("form", { "data-key": key, onsubmit: (event) => {
    event.preventDefault();
    act(answer, error, ask);
  } },
  openQuestions(run, (question) => {
    field.value = question;
    field.focus();
  }),
  el("label", { for: "follow-up" }, "Your question"),
  field,
  el("div", { class: "actions" }, answer, research),
  el("p", { class: "quiet-text" },
    "An answer uses only the quotes behind this report. New research starts another search that knows about it."),
  error);
}
