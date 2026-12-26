/** One field that finds everything: passages in reports, quotes, answers, documents, questions and things to do. It
 *  opens over any page with ⌘K or Ctrl+K, and Enter goes to the very place. */

import { post } from "./api.js";
import { $, el, patch } from "./dom.js";
import { number, when } from "./format.js";
import { icon } from "./icons.js";
import { arrange, current, inWords } from "./list.js";
import * as runs from "./runs.js";
import { seek } from "./tint.js";
import { unread } from "./unread.js";

const PAUSE = 150; // ms after the last letter, before the server is asked
const FEW = 5; // entries of a kind
const MAC = /Mac|iPhone|iPad/.test(navigator.platform);

let dialog, field, list, commands; // `commands(words)` tells what can be done on this page (app.js)
let found = null; // { words, runs, documents }: what the server found last
let lost = false; // the server could not search
let entries = [], at = 0; // what is listed, and which of them is chosen
let asked = 0, timer;

/* ---------- What there is to choose from ---------- */

/** A text with the words that were looked for tinted. */
export function hits(text, words) {
  if (!words.length) return [text];
  const any = new RegExp(`(${words.map((word) => word.replace(/[^\p{L}\p{N}]/gu, "\\$&")).join("|")})`, "gi");
  return text.split(any).map((part, i) => (i % 2 ? el("mark", { class: "hit" }, part) : part));
}

const go = (hash) => () => { location.hash = hash; };
const DRAWN = { waiting: "you", running: "round", queued: "rest", stopped: "pause", failed: "alert", done: "report" };
const KINDS = { report: ["In your reports", "report"], quote: ["Quotes", "match"], answer: ["Answers", "ask"] };

/** The groups of entries for what is in the field: [{ name, items: [{ icon, title, text, note, run }] }]. */
function groups() {
  const text = field.value.trim(), doing = text.startsWith(">"), words = (doing ? text.slice(1) : text).toLowerCase().split(/\s+/).filter(Boolean);
  const all = runs.all(), tasks = commands(doing ? "" : text), fits = ({ label }) => words.every((word) => label.toLowerCase().includes(word));
  const question = (run, note) => ({ icon: DRAWN[run.status], title: hits(run.question, words), note, run: go(run.id) });
  const does = (task) => ({ icon: task.icon, title: hits(task.label, words), text: task.note, run: task.run });
  if (doing) return [{ name: "What you can do", items: tasks.here.concat(tasks.always).filter(fits).map(does) }];
  if (!words.length) {
    const now = current(all, unread(all)).slice(0, 4), other = arrange(all).shown.filter((run) => !now.includes(run)).slice(0, FEW);
    return [
      { name: "Right now", items: now.map((run) => question(run, inWords(run))) },
      { name: "On this page", items: tasks.here.slice(0, FEW).map(does) },
      { name: "Your last research", items: other.map((run) => question(run, when(run.created))) },
      { name: "Go to", items: tasks.always.map(does) },
    ];
  }
  const here = found?.words === text ? found : { runs: [], documents: [], ...found }; // the last results stay until the next ones are there
  const placed = Object.entries(KINDS).map(([kind, [name, drawn]]) => ({ name, items: here.runs.filter((hit) => hit.kind === kind).slice(0, FEW)
    .map((hit) => ({ icon: drawn, title: hits(kind === "quote" ? hit.title : hit.question, words), text: hits(hit.text, words), said: true,
      note: hit.reports > 1 ? `in ${number(hit.reports)} reports` : kind === "report" ? hit.title : when(hit.created),
      run: () => { seek(words); go(`${hit.run}/${hit.part}`)(); } })) }));
  return [
    { name: "Your questions", items: arrange(all, text).shown.slice(0, FEW).map((run) => question(run, when(run.created))) },
    ...placed,
    { name: "Your documents", items: here.documents.slice(0, FEW).map((doc) => ({ icon: "file", title: hits(doc.name, words), text: doc.text && hits(doc.text, words), said: true, run: go(`documents/${doc.id}`) })) },
    { name: "What you can do", items: tasks.here.concat(tasks.always).filter(fits).map(does) },
    { name: "Ask", items: tasks.ask.map((task) => ({ icon: task.icon, title: task.label, text: task.note, run: task.run })) },
  ];
}

/* ---------- The list ---------- */

function draw() {
  const shown = groups().filter(({ items }) => items.length);
  entries = shown.flatMap(({ items }) => items);
  at = Math.min(at, Math.max(0, entries.length - 1));
  let n = -1;
  patch(list, shown.map(({ name, items }) => [
    el("li", { class: "group", role: "presentation", "data-key": name }, name),
    items.map((item, i) => {
      const mine = n += 1;
      return el("li", { role: "option", id: `option-${mine}`, "aria-selected": String(mine === at), "data-key": `${name}-${i}`,
        onclick: () => choose(mine), onpointermove: () => { if (at !== mine) { at = mine; mark(false); } } },
      icon(item.icon), el("div", {}, el("p", { class: "title", dir: "auto" }, item.title), item.text && el("p", { class: `excerpt${item.said ? " said" : ""}`, dir: "auto" }, item.text)),
      item.note && el("span", { class: "note" }, item.note));
    })]));
  mark(true);
  const text = field.value.trim(), none = text && !text.startsWith(">") && found?.words === text && !found.runs.length && !found.documents.length;
  patch(dialog.querySelector(".finds"), lost ? "Reports and documents could not be searched, because the server does not answer."
    : none ? "No report and no document has these words." : "");
}

/** Show which entry is chosen, and tell it to screen readers, while the focus stays in the field. */
function mark(scroll) {
  for (const option of list.querySelectorAll("[role=option]")) option.ariaSelected = String(option.id === `option-${at}`);
  field.setAttribute("aria-activedescendant", entries.length ? `option-${at}` : "");
  if (scroll) $(`option-${at}`)?.scrollIntoView({ block: "nearest" });
}

function choose(n) {
  const entry = entries[n];
  if (!entry) return;
  dialog.close();
  entry.run();
}

async function search() {
  const words = field.value.trim(), mine = asked += 1;
  if (words.length < 2 || words.startsWith(">")) return draw();
  try {
    const result = await post("search", { words: words.slice(0, 200) });
    if (mine !== asked) return; // something else was typed in the meantime
    found = { words, ...result };
    lost = false;
  } catch {
    lost = true;
  }
  at = 0;
  draw();
}

/** Open it, or close it if it is open. */
export function toggle() {
  if (dialog.open) return dialog.close();
  if (document.querySelector("dialog[open]") || $("bar").hidden) return; // something else wants an answer first
  field.value = "";
  at = 0;
  found = null;
  draw();
  dialog.showModal();
}

/** `tasks` is told what is in the field, and gives { here, always, ask }: what can be done on the page that is open,
 *  what can be done everywhere, and what the words in the field could be asked as. */
export function startPalette(tasks) {
  commands = tasks;
  field = el("input", { type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "finds", "aria-autocomplete": "list", autocomplete: "off",
    autocapitalize: "off", spellcheck: "false", maxlength: 1000, enterkeyhint: "go", placeholder: "Find anything, or ask something new",
    "aria-label": "Find a question, a passage, a source or something to do", autofocus: true });
  list = el("ul", { role: "listbox", id: "finds", "aria-label": "Found" });
  const key = (...names) => names.map((name) => el("kbd", {}, name));
  dialog = el("dialog", { class: "finder", "aria-label": "Find anything" },
    el("div", { class: "field" }, icon("round"), field, el("button", { type: "button", class: "quiet", onclick: () => dialog.close() }, "Close")),
    el("div", { class: "found" }, list, el("p", { class: "finds", role: "status" })),
    el("p", { class: "keys", "aria-hidden": "true" }, el("span", {}, key("↑", "↓"), " to choose"), el("span", {}, key("↵"), " to open"),
      el("span", {}, key(">"), " for things to do"), el("span", {}, key("esc"), " to close")));
  document.body.append(dialog);
  field.oninput = () => {
    at = 0;
    draw(); // what this page knows itself is there at once
    clearTimeout(timer);
    timer = setTimeout(search, PAUSE);
  };
  field.onkeydown = (event) => {
    if (event.isComposing) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step && entries.length) at = (at + step + entries.length) % entries.length;
    else if (event.key !== "Enter") return;
    event.preventDefault();
    if (step) mark(true);
    else choose(at);
  };
  dialog.addEventListener("click", ({ target }) => { if (target === dialog) dialog.close(); }); // beside it
  addEventListener("keydown", (event) => {
    if (event.key.toLowerCase() !== "k" || !(MAC ? event.metaKey : event.ctrlKey) || event.altKey || event.shiftKey) return;
    event.preventDefault();
    toggle();
  });
  $("nav-find").onclick = toggle;
  $("nav-find").title = MAC ? "⌘K" : "Ctrl+K";
}
