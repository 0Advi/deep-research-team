/** A new version of a run: other questions or fewer sources, without doing the same research again. */

import { act, el } from "../dom.js";
import { RECORDED } from "../edition.js";
import { plural, when } from "../format.js";
import { icon } from "../icons.js";
import { picker } from "../models.js";
import * as runs from "../runs.js";
import { place } from "./evidence.js";
import { editor, extras } from "./questions.js";
import { kept } from "./state.js";

const MOST = 50; // the server takes no more
let folded = null;

/** Whether there is research that a new version could use again. */
export const reusable = (run) => !RECORDED && ["done", "failed", "stopped"].includes(run.status)
  && Object.values(run.lanes).some((lane) => lane.findings?.length);

export function version(run) {
  if (!reusable(run)) return null;
  const key = `version-${run.id}-${run.events}`;
  if (folded?.dataset.key !== key) folded = build(run, key);
  const newer = runs.all().filter((other) => other.branch_of === run.id);
  return [
    el("h2", {}, "Make a new version"),
    el("p", {}, "Change the questions or leave out a source, and have a new report written. "
      + "What the team already found is used again, and this version stays as it is."),
    newer.length > 0 && el("p", { "data-key": "newer" }, "Newer versions: ", newer.map((other, i) => [
      i > 0 && ", ", el("a", { href: `#${other.id}` }, when(other.created))])),
    folded,
  ];
}

function build(run, key) {
  const error = el("p", { class: "error", role: "alert" });
  const go = el("button", { class: "primary" }, icon("version"), "Make the new version");
  const asked = run.rounds.flatMap((round) => round.questions);
  const questions = editor(asked.map(({ id, question }) => ({ question, why: result(run, run.lanes[id]) })),
    MOST, "New. A researcher looks into it");
  const sources = run.sources.map((source) => ({ ...source, use: el("input", { type: "checkbox", checked: true }) }));
  const options = extras(run.options);
  const model = picker(key, run.model.replace(": ", ":"), "Model for the new version");

  const body = () => {
    const plan = questions.values();
    const same = plan.length === asked.length && plan.every((text, i) => text === asked[i].question);
    const out = sources.filter(({ use }) => !use.checked).map(({ url }) => [url, "drop"]);
    return { plan: same ? null : plan, choices: Object.fromEntries(out), model: model.value, ...options.values() };
  };
  return el("details", { id: "version-form", tabindex: "-1", "data-key": key },
    el("summary", {}, "Choose what to change"),
    el("form", { onsubmit: (event) => {
      event.preventDefault();
      act(go, error, () => runs.start(body(), `runs/${run.id}/branch`));
    } },
    el("h3", {}, "Questions"),
    questions.nodes,
    sources.length > 0 && el("fieldset", { class: "use" },
      el("legend", {}, "Sources to use again"),
      sources.map((source) => el("label", { class: "check" }, source.use,
        el("b", { class: "num" }, source.n),
        el("span", { dir: "auto" }, source.title, " ", el("span", { class: "from" }, place(source)))))),
    el("fieldset", {}, el("legend", { class: "sr" }, "Options"), options.nodes),
    el("div", { class: "actions" }, go, el("span", { class: "quiet-text" }, "with"), model.parentNode),
    error));
}

/** What the research on a question brought, for someone who decides whether to keep the question. */
function result(run, lane) {
  if (!lane.findings) return "Not finished. A researcher tries again";
  const good = kept(run, lane);
  return good ? `${plural(good, "quote")} to use again` : "Brought nothing usable";
}
