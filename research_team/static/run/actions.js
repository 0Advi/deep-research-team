/** The buttons beside a run's title.
 *
 *  To add something to do with a finished report, add an entry to `REPORT`: a `label`, and either
 *  `run(run)`, which may be async and may return a new label to confirm, or `href(run)` for a link.
 *  With `when(run)`, it is only there if that is true. */

import { post, remove } from "../api.js";
import { act, confirmed, el } from "../dom.js";
import { drop } from "../runs.js";
import { blocks, write } from "./markdown.js";
import { reusable } from "./version.js";

const reportFile = (run) => `/api/runs/${run.id}/report.md`;

const REPORT = [
  // Browsers only let secure pages use the clipboard.
  navigator.clipboard && { label: "Copy report", run: copy },
  { label: "Download", href: reportFile },
  { label: "Print", run: () => window.print() },
  { label: "New version", when: reusable, href: (run) => `#${run.id}/version-form` },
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

export function actions(run, error) {
  const button = (label, task, props = {}) => el("button", { type: "button", "data-key": label, ...props,
    onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
      const news = await task(run);
      if (!news) return;
      currentTarget.textContent = news;
      setTimeout(() => { currentTarget.textContent = label; }, 2500);
    }) }, label);
  return [
    run.status === "running" && button("Stop", () => post(`runs/${run.id}/stop`)),
    run.report !== null && REPORT.filter(({ when }) => !when || when(run)).map((action) => (action.href
      ? el("a", { class: "button", href: action.href(run), "data-key": action.label }, action.label)
      : button(action.label, action.run))),
    button("Delete", deleteRun, { class: "quiet" }),
  ];
}
