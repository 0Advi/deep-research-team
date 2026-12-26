/** Asking about words in a report. Mark some, and a small bar offers to ask about them or to copy them with their
 *  source. The question is typed right there, and it stays beside the paragraph that it is about. */

import { post } from "../api.js";
import { $, act, el, onEnter, patch, say, textOf } from "../dom.js";
import { icon } from "../icons.js";
import { tell } from "../notify.js";
import { start } from "../runs.js";

const PAUSE = 200; // ms without a change, after which somebody is done marking
const LONGEST = 600; // characters of a passage that the server takes
const FINGER = matchMedia("(pointer: coarse)"); // there the system has a bar of its own at the marked words

let bar = null, form = null; // both are made when they are needed for the first time
let passage = null; // { run, view, text, range, sources }: what the form is about
let typed = ""; // what was typed is still there if the form was closed by accident

/** Have a question answered from the evidence of a run. `about` is the passage of the report that it is about. */
export async function ask(run, view, question, about = "") {
  run.asking = { question, about, since: Date.now() };
  view.draw();
  try {
    // The list may be a new one by now, if you left and came back.
    const answer = await post(`runs/${run.id}/ask`, { question, about });
    run.answers.push(answer);
  } finally {
    run.asking = null;
    view.draw();
  }
  tell(run, "The answer is ready", question, `answer-${run.answers.length - 1}`);
}

/** Whether a passage begins in this text. It may go on in the next one. */
export function begins(text, about) {
  const at = text.indexOf(about.slice(0, 24)), rest = text.slice(at);
  return at >= 0 && (rest.startsWith(about) || about.startsWith(rest));
}

const ASIDE = ".side, .note-card, .glance"; // what stands in a text and is not part of it

/** The words that are marked in a text of this page, without the numbers of the sources: { text, range, sources }. */
export function marked() {
  const selection = getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0), box = (node) => (node instanceof Element ? node : node.parentElement);
  const from = box(range.startContainer), prose = from?.closest(".prose:not(.draft)");
  if (!prose || !prose.contains(range.endContainer) || from.closest(ASIDE)) return null;
  const numbers = (node) => [...new Set([...node?.querySelectorAll(".cite") ?? []].map((cite) => Number(cite.textContent)))];
  const copy = el("div", {}, range.cloneContents()), own = numbers(copy);
  for (const other of copy.querySelectorAll(ASIDE)) other.remove();
  const text = textOf(copy).slice(0, LONGEST);
  return text.length > 2 ? { text, range, sources: own.length ? own : numbers(from.closest(".row")) } : null;
}

/** Put something at the marked words. It lies in the page and not in the window, so that it moves along. */
function place(node, box, below) {
  const wide = node.offsetWidth, high = node.offsetHeight;
  const x = Math.max(12, Math.min(below ? box.left : box.left + box.width / 2 - wide / 2, innerWidth - wide - 12));
  const above = !below && box.top - high > 80; // clear of what stays at the top of a small window
  node.style.setProperty("left", `${x + scrollX}px`);
  node.style.setProperty("top", `${(above ? box.top - high - 8 : box.bottom + 10) + scrollY}px`);
}

const hide = () => bar?.classList.remove("open");

/** Offer something for the marked words, or take the offer back. */
function offer(run, view) {
  const words = run?.status === "done" && run.sources.length > 0 && marked();
  if (!words) return hide();
  if (!bar) document.body.append(bar = el("div", { class: "on-words", role: "toolbar", "aria-label": "With the marked words" }));
  const button = (name, label, task) => el("button", { type: "button", class: "quiet", onclick: () => { hide(); task(); } }, icon(name), label);
  patch(bar, button("ask", "Ask about this", () => askAbout(run, view, words)),
    navigator.clipboard && button("copy", "Copy with source", () => copy(run, words)));
  bar.classList.toggle("foot", FINGER.matches);
  if (!FINGER.matches) place(bar, words.range.getClientRects()[0]);
  bar.classList.add("open");
}

async function copy(run, { text, sources }) {
  const list = sources.map((n) => run.sources.find((source) => source.n === n)).filter(Boolean)
    .map(({ title, link, url }) => `${title}${/^https?:/.test(link || url) ? `, ${link || url}` : ""}`);
  await navigator.clipboard.writeText(`“${text}”\n\nFrom the report “${run.question}”${list.length ? `, which cites:\n${list.join("\n")}` : ""}`);
  say(list.length ? "Copied, with where it comes from." : "Copied.");
}

/** Open the form for a question about these words. */
export function askAbout(run, view, words) {
  form ??= build();
  passage = { run, view, ...words };
  form.querySelector(".passage").textContent = words.text;
  form.querySelector("textarea").value = typed;
  form.querySelector(".error").textContent = "";
  // The field takes the focus, and with it the marking, so the words get another one.
  globalThis.CSS?.highlights?.set("asked", new Highlight(words.range));
  form.showPopover();
  if (!FINGER.matches) place(form, [...words.range.getClientRects()].at(-1), true);
  form.querySelector("textarea").focus({ preventScroll: true });
}

function build() {
  const error = el("p", { class: "error", role: "alert" });
  const field = el("textarea", { id: "about-words", rows: 2, minlength: 3, maxlength: 700, required: true, dir: "auto" });
  const answer = el("button", { class: "primary" }, icon("ask"), "Answer from this evidence");
  const research = el("button", { type: "button", class: "quiet" }, icon("plan"), "Start new research");
  const close = () => { typed = ""; box.hidePopover(); };
  field.oninput = () => { typed = field.value; };
  field.onkeydown = onEnter(() => box.querySelector("form").requestSubmit());
  research.onclick = () => act(research, error, async () => {
    if (!field.reportValidity()) return;
    const { run, text } = passage;
    await start({ ...run.options, question: `${field.value.trim()} (about “${text.slice(0, 200)}”)`, follows: run.id });
    close();
  });
  const box = el("div", { class: "composer", popover: "auto", "aria-label": "Ask about this passage" }, el("form", { onsubmit: (event) => {
    event.preventDefault();
    const { run, view, text } = passage, question = field.value;
    close();
    ask(run, view, question, text).catch((problem) => {
      typed = question; // it is still there when the form opens again
      say(problem.message);
    });
  } },
  el("p", { class: "passage", dir: "auto" }), el("label", { for: "about-words", class: "sr" }, "Your question about it"), field,
  el("div", { class: "actions" }, answer, research), error));
  box.addEventListener("toggle", ({ newState }) => { if (newState === "closed") globalThis.CSS?.highlights?.delete("asked"); });
  document.body.append(box);
  return box;
}

/** Look out for marked words. `current()` gives the run on the page. */
export function startAsking(current, view) {
  let timer, pressed = false;
  const soon = () => {
    clearTimeout(timer);
    if (!pressed) timer = setTimeout(() => offer($("run").hidden ? null : current(), view), PAUSE);
  };
  document.addEventListener("selectionchange", soon);
  addEventListener("pointerdown", ({ target }) => {
    if (bar?.contains(target)) return;
    pressed = true;
    hide();
  });
  for (const over of ["pointerup", "pointercancel"]) addEventListener(over, () => { pressed = false; soon(); });
  addEventListener("keydown", ({ key }) => { if (key === "Escape") hide(); });
}
