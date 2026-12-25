/** Looking again: the same question researched anew, now or regularly, and what has changed since. */

import { api, post } from "../api.js";
import { act, el } from "../dom.js";
import { plural, when } from "../format.js";
import { icon } from "../icons.js";
import * as runs from "../runs.js";
import { sourceLink } from "./evidence.js";

const OFTEN = { 0: "Not on its own", 1: "Every day", 7: "Every week", 30: "Every month" };

const lower = (text) => text.replace(/^(Today|Yesterday)/, (word) => word.toLowerCase());

/** When the team looks again at a run in the list, or nothing. */
export const nextLook = ({ again }) => again && `Looks again ${lower(when(again.next)).replace(/^(?!today)/, "on ")}`;

export function again(run, view) {
  if (run.status !== "done") return null;
  const plan = runs.find(run.id)?.again, days = String(plan?.days ?? 0);
  const error = el("p", { class: "error", role: "alert", "data-key": "error" });
  const often = el("select", { id: "often", onchange: ({ currentTarget }) => act(currentTarget, error, async () => {
    await api(`runs/${run.id}/again`, { method: "PUT", json: { days: Number(currentTarget.value) } });
    await runs.refresh();
    view.draw();
  }) }, Object.entries(OFTEN).map(([value, text]) => el("option", { value, selected: value === days }, text)));
  return [
    el("h2", {}, "Look again"),
    el("p", {}, "The team researches the same question anew, and tells which sources are new and which are gone."),
    el("div", { class: "actions", "data-key": "often" },
      el("label", { for: "often" }, "On its own"), el("span", { class: "select" }, often),
      el("button", { type: "button", class: "quiet", onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
        const { id } = await post(`runs/${run.id}/again`);
        await runs.refresh();
        location.hash = id;
      }) }, icon("again"), "Look again now")),
    el("p", { class: "quiet-text", "data-key": "note" }, plan ? `${nextLook({ again: plan })}. If the app is not running then, it begins the next time it is.`
      : "This works while the app and the model are running. What was missed in between is made up for."),
    error,
  ];
}

/** What is different from the report before, at the top of a new one. */
export function changed(run) {
  if (!run.changes) return null;
  const { since, answer, same } = run.changes, fresh = run.changes.new, gone = run.changes.gone;
  const list = (items) => el("ul", { class: "bullets" }, items.map((source) => el("li", {},
    source.n && [el("b", { class: "num" }, source.n), " "], sourceLink(source))));
  return el("section", { class: "changed", "data-key": "changed" },
    el("h2", {}, `What changed since ${lower(when(since))}`),
    !fresh.length && !gone.length && el("p", {}, "The report rests on the same sources as before."),
    fresh.length > 0 && [el("p", {}, `${plural(fresh.length, "source")} ${fresh.length === 1 ? "is" : "are"} new:`), list(fresh)],
    gone.length > 0 && el("details", { "data-key": "gone" },
      el("summary", {}, `${plural(gone.length, "source")} from then ${gone.length === 1 ? "is" : "are"} not used any more`), list(gone)),
    same > 0 && (fresh.length > 0 || gone.length > 0) && el("p", { class: "quiet-text" }, `${plural(same, "source")} stayed.`),
    answer && el("details", { "data-key": "then" }, el("summary", {}, "The short answer then"), el("p", { class: "statement", dir: "auto" }, answer)));
}
