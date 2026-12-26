/** Looking again: the same question researched anew, now or regularly, and what has changed since. */

import { api, post } from "../api.js";
import { act, el } from "../dom.js";
import { RECORDED } from "../edition.js";
import { number, plural, when } from "../format.js";
import { icon } from "../icons.js";
import * as runs from "../runs.js";
import { sourceLink } from "./evidence.js";

const OFTEN = { 0: "Not on its own", 1: "Every day", 7: "Every week", 30: "Every month" };

const lower = (text) => text.replace(/^(Today|Yesterday)/, (word) => word.toLowerCase());

/** When the team looks again at a run in the list, or nothing. */
export const nextLook = ({ again }) => again && `Looks again ${lower(when(again.next)).replace(/^(?!today)/, "on ")}`;

export function again(run, view) {
  if (run.status !== "done" || RECORDED) return null;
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

/** What is different from the report before, for the box below the short answer (glance.js). */
export function changed(run) {
  if (!run.changes) return null;
  const { since, answer, same, new: fresh, gone, reworded = [] } = run.changes, then = lower(when(since)).replace(/^(?!today|yesterday)/, "on ");
  const count = (items, word, noun) => items.length > 0 && `${noun ? plural(items.length, "source") : number(items.length)} ${items.length === 1 ? "is" : "are"} ${word}`;
  const pages = new Set(reworded.map(({ url }) => url)).size;
  const all = [count(fresh, "new", true), count(gone, "gone", !fresh.length), pages && `${plural(pages, "page")} ${pages === 1 ? "says" : "say"} something else`].filter(Boolean);
  const news = all.length > 2 ? `${all.slice(0, -1).join(", ")} and ${all.at(-1)}` : all.join(" and ");
  const list = (title, items) => items.length > 0 && [el("p", {}, title), el("ul", { class: "bullets" }, items.map((source) => el("li", {},
    source.n && [el("b", { class: "num" }, source.n), " "], sourceLink(source))))];
  return el("details", { "data-key": "changed" },
    el("summary", {}, icon("again"), el("span", {}, news ? [el("strong", {}, news), ` since the report of ${then.replace(/^on /, "")}. `]
      : `Rests on the same sources as the report of ${then.replace(/^on /, "")}. `, el("u", {}, news ? "See which" : "See the answer then"))),
    el("div", {},
      reworded.length > 0 && [el("p", {}, "What pages say by now:"), el("ul", {}, reworded.map((item) => el("li", { dir: "auto" },
        el("p", {}, el("s", {}, item.before)), el("p", {}, item.after || el("em", {}, "The page does not say this any more.")),
        el("p", { class: "fine" }, sourceLink(item)))))],
      list("New:", fresh), list("Not used any more:", gone),
      news && same > 0 && el("p", { class: "fine" }, `${plural(same, "source")} stayed.`),
      answer && [el("p", {}, `The short answer ${then}:`), el("p", { class: "statement", dir: "auto" }, answer)]));
}
