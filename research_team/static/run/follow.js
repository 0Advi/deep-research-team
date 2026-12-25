/** Asking about a finished report: from its evidence, or with new research. */

import { post } from "../api.js";
import { act, el, onEnter } from "../dom.js";
import { duration } from "../format.js";
import { tell } from "../notify.js";
import { start } from "../runs.js";
import { doubtList, prose } from "./report.js";

let form = null;

export function follow(run, view) {
  if (run.status !== "done" || !run.sources.length) return null;
  const key = `follow-${run.id}`;
  if (form?.dataset.key !== key) form = build(run, view, key);
  return [
    el("h2", {}, "Ask about this report"),
    run.answers.map((answer, i) => {
      const scope = `answer-${i}`;
      const rows = el("div", { class: "prose" }, prose(run, view, scope, answer.text, { doubts: answer.doubts }));
      return el("section", { class: "answer", id: scope, tabindex: "-1", "data-key": scope },
        el("h3", { dir: "auto" }, answer.question), doubtList(run, scope, answer.doubts ?? [], rows, true), rows);
    }),
    run.asking && el("section", { class: "answer", "data-key": "asking" },
      el("h3", { dir: "auto" }, run.asking.question),
      el("p", { class: "draft-note" }, "Reading the evidence. A local model can take several minutes. ",
        el("time", { "data-since": run.asking.since }, duration(0)))),
    form,
  ];
}

function build(run, view, key) {
  const error = el("p", { class: "error", role: "alert" });
  const field = el("textarea", { id: "follow-up", rows: 2, minlength: 3, maxlength: 1000, required: true, dir: "auto" });
  const answer = el("button", { class: "primary" }, "Answer from this evidence");
  const research = el("button", { type: "button" }, "Start new research");
  field.onkeydown = onEnter(() => form.requestSubmit());
  research.onclick = () => act(research, error, async () => {
    if (field.reportValidity()) await start({ question: field.value, follows: run.id });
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

  // What the reviewer still missed after the last round makes good next questions.
  const gaps = run.rounds.at(-1)?.review?.gaps ?? [];
  return el("form", { "data-key": key, onsubmit: (event) => {
    event.preventDefault();
    act(answer, error, ask);
  } },
  gaps.length > 0 && el("div", { class: "gaps" },
    el("p", {}, "The team left these open:"),
    el("ul", { class: "plain" }, gaps.map((gap) => el("li", {},
      el("button", { type: "button", class: "quiet", dir: "auto", onclick: () => {
        field.value = gap.question;
        field.focus();
      } }, gap.question))))),
  el("label", { for: "follow-up" }, "Your question"),
  field,
  el("div", { class: "actions" }, answer, research),
  el("p", { class: "quiet-text" },
    "An answer uses only the quotes behind this report. New research starts another search that knows about it."),
  error);
}
