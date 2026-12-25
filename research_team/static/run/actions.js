/** The buttons beside a run's title.
 *
 *  To add something to do with a finished report, add an entry to `REPORT`, or to `FILES` for the list that
 *  "Save" opens: a `label`, the name of an `icon`, and either `run(run, view)`, which may be async and may
 *  return a word to confirm, or `href(run)` for a link. With `when(run)`, it is only there if that is true. */

import { post, remove } from "../api.js";
import { act, confirmed, el, patch } from "../dom.js";
import { plural } from "../format.js";
import { icon } from "../icons.js";
import { drop } from "../runs.js";
import { canRead, listen, reading } from "./listen.js";
import { blocks, write } from "./markdown.js";
import { reusable } from "./version.js";

const reportFile = (run) => `/api/runs/${run.id}/report.md`;

const file = (label, name, ending, note) => ({ label, icon: name, note, href: (run) => `/api/runs/${run.id}/report.${ending}` });
const FILES = [
  file("Web page", "web", "html", "Shows the quotes behind it anywhere, without this app"),
  file("Markdown", "report", "md", "Text for notes and other programs"),
  file("Citations", "official", "bib", "The sources, for Zotero and others (BibTeX)"),
  { label: "Print or PDF", icon: "print", note: "The report with its sources", run: () => window.print() },
];

const REPORT = [
  // Browsers only let secure pages use the clipboard.
  navigator.clipboard && { label: "Copy report", icon: "copy", run: copy },
  { label: "Save", icon: "save", list: FILES },
  { label: "Listen", icon: "sound", when: () => canRead, run: (run, view) => listen(view.draw), stop: "Stop reading" },
  { label: "New version", icon: "version", when: reusable, href: (run) => `#${run.id}/version-form` },
].filter(Boolean);

/** Copy the report twice: with headings and links for documents and mail, as Markdown for the rest. */
async function copy(run) {
  const markdown = fetch(reportFile(run)).then((response) => (response.ok ? response.text() : Promise.reject()));
  const blob = (type, make) => markdown.then((text) => new Blob([make(text)], { type }));
  try {
    await navigator.clipboard.write([new ClipboardItem({
      "text/html": blob("text/html", (text) => html(text).outerHTML),
      "text/plain": blob("text/plain", (text) => text),
    })]);
  } catch {
    throw new Error("The browser could not copy the report. Click on the page and try again, or download it.");
  }
  return "Copied";
}

/** Markdown as plain HTML, without anything of this page. It is built from nodes and read back, so any
 *  markup inside the text is escaped. */
function html(markdown) {
  const cite = (n) => ` [${n}]`;
  const list = ({ tag, start, items }) => el(tag, { start: tag === "ol" && start }, items.map((item) => {
    const entry = write(el("li"), item.text, cite);
    if (item.list) entry.append(list(item.list));
    return entry;
  }));
  const cells = (row, tag) => el("tr", {}, row.map((cell) => write(el(tag), cell, cite)));
  return el("div", {}, blocks(markdown).map((block, i) => {
    if (block.items) return list(block);
    if (block.rows) return el("table", {}, block.rows.map((row, n) => cells(row, n ? "td" : "th")));
    return write(el(i ? block.tag : "h1"), block.text ?? "", cite); // it starts with the question
  }));
}

/** Have the report written from what is there so far. */
async function writeNow(run) {
  const lanes = Object.values(run.lanes), back = lanes.filter((lane) => lane.findings?.length).length;
  const sure = await confirmed({
    title: "Write the report now?",
    text: `${back} of ${plural(lanes.length, "question")} ${back === 1 ? "has" : "have"} evidence. Whoever is at work finishes `
      + "that step, and the report names the rest as open questions.",
    yes: "Write it now", no: "Keep looking", calm: true,
  });
  if (sure) await post(`runs/${run.id}/hurry`);
}

async function deleteRun(run) {
  const sure = await confirmed({
    title: "Delete this research?",
    text: "This removes the question, its report and its evidence. You can’t undo it.",
    yes: "Delete", no: "Keep it",
  });
  if (!sure) return;
  await remove(`runs/${run.id}`);
  drop(run.id); // its page closes itself
}

/** Say on the button itself that it worked, for a moment. It keeps its width, so nothing beside it moves. */
function confirm(button, word, before) {
  button.style.setProperty("min-width", `${button.offsetWidth}px`);
  button.classList.add("did");
  patch(button, icon("tick"), word);
  setTimeout(() => {
    button.style.removeProperty("min-width");
    button.classList.remove("did");
    patch(button, before);
  }, 2500);
}

/** A button that opens a list. The browser closes it again when something else is pressed. */
function menu(run, { label, icon: name, list }) {
  const id = `menu-${name}`, done = () => document.getElementById(id).hidePopover();
  return [
    el("button", { type: "button", class: "quiet opens", popovertarget: id, "data-key": label }, icon(name), label),
    el("div", { id, class: "menu", popover: "auto", "data-key": id }, list.map((item) => {
      const inside = [icon(item.icon), el("span", {}, el("strong", {}, item.label), " ", el("span", {}, item.note))];
      return item.href ? el("a", { href: item.href(run), "data-key": item.label, onclick: done }, inside)
        : el("button", { type: "button", class: "bare", "data-key": item.label, onclick: () => {
          done();
          item.run(run);
        } }, inside);
    }))];
}

export function actions(run, view, error) {
  const button = (label, name, task, props = {}) => el("button", { type: "button", "data-key": label, ...props,
    onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
      const word = await task(run, view);
      if (word) confirm(currentTarget, word, [icon(name), label]);
    }) }, icon(name), label);
  const show = (action) => {
    const { label, icon: name, href, list, stop, run: task } = action;
    if (list) return menu(run, action);
    if (href) return el("a", { class: "button quiet", href: href(run), "data-key": label }, icon(name), label);
    if (stop && reading()) return button(stop, "stop", task, { class: "quiet" });
    return button(label, name, task, { class: task === copy ? null : "quiet" });
  };
  const back = Object.values(run.lanes).some((lane) => lane.findings?.some(({ verified }) => verified));
  return [
    run.status === "running" && back && !run.drafts.length && !run.hurried && button("Write it now", "write", writeNow, { class: "quiet" }),
    run.status === "running" && button("Stop", "stop", () => post(`runs/${run.id}/stop`)),
    run.report !== null && REPORT.filter(({ when }) => !when || when(run)).map(show),
    button("Delete", "bin", deleteRun, { class: "quiet delete" }),
  ];
}
