/** The buttons beside a run's title.
 *
 *  To add something to do with a finished report, add an entry to `REPORT`: a `label`, the name of an
 *  `icon`, and either `run(run)`, which may be async and may return a word to confirm, or `href(run)` for a
 *  link, with a `word` if the page stays. With `when(run)`, it is only there if that is true. */

import { post, remove } from "../api.js";
import { act, confirmed, el, patch } from "../dom.js";
import { icon } from "../icons.js";
import { drop } from "../runs.js";
import { blocks, write } from "./markdown.js";
import { reusable } from "./version.js";

const reportFile = (run) => `/api/runs/${run.id}/report.md`;

const REPORT = [
  // Browsers only let secure pages use the clipboard.
  navigator.clipboard && { label: "Copy report", icon: "copy", run: copy },
  { label: "Download", icon: "save", href: reportFile, word: "On its way" },
  { label: "Print", icon: "print", run: () => window.print() },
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

export function actions(run, error) {
  const button = (label, name, task, props = {}) => el("button", { type: "button", "data-key": label, ...props,
    onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
      const word = await task(run);
      if (word) confirm(currentTarget, word, [icon(name), label]);
    }) }, icon(name), label);
  const link = ({ label, icon: name, href, word }) => el("a", { class: "button quiet", href: href(run), "data-key": label,
    onclick: word && (({ currentTarget }) => confirm(currentTarget, word, [icon(name), label])) }, icon(name), label);
  return [
    run.status === "running" && button("Stop", "stop", () => post(`runs/${run.id}/stop`)),
    run.report !== null && REPORT.filter(({ when }) => !when || when(run)).map((action) => (action.href
      ? link(action) : button(action.label, action.icon, action.run, { class: action.run === copy ? null : "quiet" }))),
    button("Delete", "bin", deleteRun, { class: "quiet delete" }),
  ];
}
