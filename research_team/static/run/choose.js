/** Choosing the evidence before the report is written: use a quote, leave it out, or insist on it. */

import { post } from "../api.js";
import { act, el, setText } from "../dom.js";
import { plural } from "../format.js";
import { disputes } from "./disputes.js";
import { about, sourceLink } from "./evidence.js";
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
  const more = el("textarea", { id: "more", rows: 2, maxlength: 8000, dir: "auto" });
  const go = el("button", { class: "primary" });

  const asks = () => more.value.trim() !== "" || !sources.length;
  const ticked = () => groups.map((group) => group.entries.filter((entry) => entry.used()).length).filter(Boolean);
  const show = () => {
    const used = ticked();
    const quotes = used.reduce((all, n) => all + n, 0);
    setText(sum, !sources.length ? "" : quotes ? `${plural(quotes, "quote")} from ${plural(used.length, "source")}`
      : "Nothing is ticked");
    setText(go, asks() ? "Research this first" : "Write the report");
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
  el("div", { class: "decide" }, go, sum, error));
}

/** A source with its quotes. */
function group(source, entries, changed) {
  const all = entries.length > 1 && el("button", { type: "button", class: "quiet", onclick: () => {
    const use = !entries.some((entry) => entry.used());
    entries.forEach((entry) => entry.set(use));
    changed();
  } });
  const node = el("li", {},
    el("div", { class: "row" },
      el("p", { class: "source" }, el("b", {}, source.n), " ", sourceLink(source)),
      el("div", { class: "side" }, about(source))),
    el("ul", {}, entries.map((entry) => entry.node)),
    all);
  const label = () => all && setText(all, entries.some((entry) => entry.used()) ? "Leave out this source" : "Use this source");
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
  const use = el("input", { type: "checkbox", checked: !why });
  const pin = el("button", { type: "button", class: "quiet pin", "aria-pressed": String(insisted) }, "Insist on this quote");
  const node = el("li", { class: "row" },
    el("div", {},
      el("label", { class: "check" }, use, el("span", { dir: "auto" }, el("mark", {}, quote))),
      claim !== quote && el("p", { class: "claim", dir: "auto" }, claim),
      pin),
    el("div", { class: "side" },
      why === LEFT_OUT ? el("p", { class: "yours" }, why)
        : why && el("p", { class: "objection", dir: "auto" }, `Thrown out. ${why}`),
      preview && el("p", {}, "From a search result or abstract. The full text was not read")));
  const insists = () => pin.ariaPressed === "true";
  const set = (used, insist = used && insists()) => {
    use.checked = used;
    pin.ariaPressed = String(insist);
    node.classList.toggle("out", !used);
    watcher();
  };
  use.onchange = () => { set(use.checked); changed(); };
  pin.onclick = () => { set(use.checked || !insists(), !insists()); changed(); };
  set(!why);

  return {
    node, set,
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
