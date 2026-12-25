/** Choosing the evidence before the report is written: use a quote, leave it out, or insist on it. */

import { post } from "../api.js";
import { act, el, patch, setText } from "../dom.js";
import { plural } from "../format.js";
import { icon } from "../icons.js";
import { disputes } from "./disputes.js";
import { heading } from "./evidence.js";
import { lines, openQuestions } from "./questions.js";
import { LEFT_OUT, waitsFor } from "./state.js";

let form = null;

/** Like the plan, the form keeps itself up to date, so what you tick is never touched. */
export function choose(run, view) {
  if (waitsFor(run) !== "evidence") return null;
  const key = `choose-${run.id}-${run.asks}`;
  if (form?.dataset.key !== key) form = build(run, view, key);
  const { sources, rejected } = run.asked;
  const nothing = sources.every(({ evidence }) =>
    evidence.every(({ id }) => rejected[id] && rejected[id] !== LEFT_OUT));
  return [
    el("h2", {}, "Choose the evidence"),
    el("p", {}, !sources.length ? "The team found nothing that it can use. Ask something else, and it looks again."
      : `${nothing ? "The reviewer threw out everything, but you decide. " : ""}The report will use only what is `
        + "ticked here, and it has to cite what you insist on."),
    run.disagreements.length > 0 && el("details", { class: "disputed", open: true, "data-key": "disputed" },
      el("summary", {}, `Sources disagree about ${plural(run.disagreements.length, "point")}`),
      disputes(run.disagreements, sources)),
    form,
  ];
}

function build(run, view, key) {
  const { sources, rejected, pinned } = run.asked;
  const error = el("p", { class: "error", role: "alert" });
  const sum = el("p", { role: "status" });
  const tally = el("p", { class: "strokes tally", "aria-hidden": "true" });
  const more = el("textarea", { id: "more", rows: 2, maxlength: 8000, dir: "auto" });
  const go = el("button", { class: "primary" });

  const asks = () => more.value.trim() !== "" || !sources.length;
  const ticked = () => groups.map((group) => group.entries.filter((entry) => entry.used()).length).filter(Boolean);
  const show = () => {
    const used = ticked();
    const quotes = used.reduce((all, n) => all + n, 0);
    setText(sum, !sources.length ? "" : quotes ? `${plural(quotes, "quote")} from ${plural(used.length, "source")}`
      : "Nothing is ticked");
    patch(go, icon(asks() ? "round" : "write"), asks() ? "Research this first" : "Write the report");
    setText(error, "");
  };
  const groups = sources.map((source) => {
    const quotes = Map.groupBy(source.evidence, ({ quote }) => quote);
    return group(source, [...quotes.values()].map((items) => entry(items, rejected, pinned, show)), show);
  });
  const add = (question) => {
    more.value = `${more.value.trimEnd()}\n${question}`.trimStart();
    more.focus();
    show();
  };
  const questions = () => {
    const list = lines(more.value);
    if (!list.length) more.focus();
    if (!list.length) throw new Error("Write down what to look for, one question on each line.");
    return list;
  };
  tally.append(...groups.map(({ entries }) => el("span", {}, entries.map((entry) => entry.stroke))));
  more.oninput = show;
  show();

  return el("form", { "data-key": key, onsubmit: (event) => {
    event.preventDefault();
    act(go, error, async () => {
      if (!asks() && !ticked().length) throw new Error("Tick at least one quote, or write down what to look for.");
      const choices = groups.flatMap((group) => group.entries).flatMap((entry) => entry.choices());
      await post(`runs/${run.id}/evidence`, {
        choices: Object.fromEntries(choices), questions: asks() ? questions() : [],
      });
      // The stream says the same, and may have said more by now.
      if (run.status === "waiting") run.status = "running";
      view.draw();
    });
  } },
  sources.length > 0 && el("ol", { class: "pick" }, groups.map((group) => group.node)),
  el("div", { class: "more" },
    openQuestions(run, add),
    el("label", { for: "more" }, "Is something missing? Write one question on each line"),
    more,
    el("p", { class: "quiet-text" }, "The team looks into them first, and then you choose again.")),
  el("div", { class: "decide" }, el("div", {}, sum, sources.length > 0 && tally, go, error)));
}

/** A source with its quotes. */
function group(source, entries, changed) {
  const all = entries.length > 1 && el("button", { type: "button", class: "quiet all", onclick: () => {
    const use = !entries.some((entry) => entry.used());
    entries.forEach((entry) => entry.set(use));
    changed();
  } });
  const node = el("li", {},
    el("div", { class: "source-row", "data-kin": source.n && `source-${source.n}` }, heading(source), all),
    el("ul", {}, entries.map((entry) => entry.node)));
  const label = () => {
    const used = entries.some((entry) => entry.used());
    node.classList.toggle("unused", !used);
    if (all) patch(all, icon(used ? "cross" : "add"), used ? "Leave out this source" : "Use this source");
  };
  entries.forEach((entry) => entry.watch(label));
  label();
  return { node, entries };
}

/** A quote with its tick. `items` are the findings with this quote: several researchers may have found it,
 *  and then the reviewer usually keeps one. */
function entry(items, rejected, pinned, changed) {
  const first = items.find(({ id }) => pinned.includes(id)) ?? items.find(({ id }) => !rejected[id]) ?? items[0];
  const { id, claim, quote, preview } = first;
  const why = rejected[id], insisted = pinned.includes(id);
  let watcher = () => {};
  const kin = `quote-${id}`;
  const stroke = el("i", { "data-kin": kin }); // stands for this quote in the tally beside the button
  const use = el("input", { type: "checkbox", checked: !why });
  const pin = el("button", { type: "button", class: "pin", "aria-pressed": String(insisted) }, icon("pin"), "Insist on this quote");
  const node = el("li", { "data-kin": kin },
    el("label", { class: "check" }, use, el("span", { dir: "auto" }, el("mark", {}, quote))),
    claim !== quote && el("p", { class: "claim", dir: "auto" }, claim),
    why === LEFT_OUT ? el("p", { class: "yours" }, why)
      : why && el("p", { class: "objection", dir: "auto" }, `Thrown out. ${why}`),
    preview && el("p", { class: "claim" }, "From a search result or abstract. The full text was not read"),
    pin);
  const insists = () => pin.ariaPressed === "true";
  const set = (used, insist = used && insists()) => {
    use.checked = used;
    pin.ariaPressed = String(insist);
    for (const { classList } of [node, stroke]) {
      classList.toggle("out", !used);
      classList.toggle("insisted", insist);
    }
    watcher();
  };
  use.onchange = () => { set(use.checked); changed(); };
  pin.onclick = () => { set(use.checked || !insists(), !insists()); changed(); };
  set(!why);

  return {
    node, stroke, set,
    used: () => use.checked,
    watch: (call) => { watcher = call; },
    /** What the server has to know, as [[finding id, choice]]: only what is different from before. */
    choices() {
      if (!use.checked) return why ? [] : items.map((item) => [item.id, "drop"]);
      if (insists()) return insisted ? [] : [[id, "pin"]];
      return why || insisted ? [[id, "use"]] : [];
    },
  };
}
