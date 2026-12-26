/** The reader's own files, and pages of the web kept with them: listing, adding several at once, dropping
 *  files and folders anywhere, removing. */

import { api, post, remove } from "./api.js";
import { $, act, confirmed, el, patch, say, setText } from "./dom.js";
import { plural } from "./format.js";
import { icon } from "./icons.js";
import { glide } from "./motion.js";

const MAX_BYTES = 20_000_000;
const READABLE = /\.(pdf|docx|html?|txt|md|csv)$/i; // of a folder, only these are taken
const MOST = 200; // files of a folder
let documents = [];
let adding = []; // [{ name, error }], where `error` is empty while the file is on its way

export async function loadDocuments() {
  documents = await api("documents");
  draw();
}

const draw = () => glide($("documents"), () => {
  $("kept").hidden = !documents.length && !adding.length;
  if (adding.length) $("kept").open = true; // so that you see how it goes
  setText($("kept").querySelector("summary"), documents.length ? plural(documents.length, "document") : "New documents");
  patch($("documents"),
    documents.map((doc) => el("li", { "data-key": doc.id },
      el("span", { class: "doc", title: doc.name }, icon(doc.link ? "web" : "file"), el("span", { dir: "auto" }, doc.name)),
      el("button", { type: "button", class: "quiet", "aria-label": `Remove ${doc.name}`,
        onclick: (event) => take(event.currentTarget, doc) }, icon("cross"), "Remove"))),
    adding.map(({ name, error }, i) => el("li", { "data-key": `new-${i}`, class: error ? "error" : "note" },
      el("span", {}, error ? `${name} was not added. ${error}` : `Adding ${name}`),
      error && el("button", { type: "button", class: "quiet", onclick: () => {
        adding = adding.filter((file) => file.name !== name);
        draw();
      } }, "Hide"))));
});

/** Show the line of a document. */
export function showDocument(id) {
  const line = $("documents").querySelector(`[data-key="${CSS.escape(id ?? "")}"]`);
  if (!line) return;
  const show = () => {
    line.scrollIntoView({ block: "center" });
    line.classList.remove("landed");
    void line.offsetWidth; // so that it shines again the second time
    line.classList.add("landed");
  };
  if ($("kept").open) return show();
  $("kept").open = true;
  requestAnimationFrame(() => requestAnimationFrame(show)); // only then does the browser know where it is
}

const take = (button, doc) => act(button, $("documents-error"), async () => {
  const sure = await confirmed({
    title: "Remove this document?",
    text: `New research will no longer search ${doc.name}. Finished reports keep their quotes from it.`,
    yes: "Remove", no: "Keep it",
  });
  if (!sure) return;
  await remove(`documents/${doc.id}`);
  await loadDocuments();
  $("files").focus();
});

async function send(file) {
  if (file.size > MAX_BYTES) throw new Error("Files can be up to 20 MB.");
  // Sending something unreadable would look as if the server did not answer.
  await file.slice(0, 1).arrayBuffer().catch(() => {
    throw new Error("It can’t be read. A folder can be dropped on this page.");
  });
  const body = new FormData();
  body.append("file", file);
  await api("documents", { method: "POST", body });
}

/** Add files one after another. A bad one is reported and does not hold up the rest. */
async function addFiles(files) {
  const batch = [...files].map((file) => ({ file, name: file.name, error: "" }));
  adding = [...adding.filter((item) => item.error), ...batch];
  draw();
  for (const item of batch) {
    try {
      await send(item.file);
      adding = adding.filter((other) => other !== item);
    } catch (problem) {
      item.error = problem.message;
    }
    await loadDocuments().catch(draw);
  }
  const added = batch.filter((item) => !item.error).length;
  const missed = batch.length - added;
  say([added && `${plural(added, "document")} added.`, missed && `${plural(missed, "file")} could not be added.`]
    .filter(Boolean).join(" "));
}

/** The files that were dropped, and those in the folders among them. */
async function dropped({ items, files }) {
  const entries = [...items].map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.some((entry) => entry.isDirectory)) return [...files];
  const found = [];
  const walk = async (entry, inside) => {
    if (found.length >= MOST || entry.name.startsWith(".")) return;
    if (entry.isFile) {
      if (!inside || READABLE.test(entry.name)) found.push(await new Promise((resolve, reject) => entry.file(resolve, reject)));
      return;
    }
    const reader = entry.createReader();
    for (;;) { // it gives a part of a long folder at a time
      const some = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
      if (!some.length) return;
      for (const one of some) await walk(one, true);
    }
  };
  for (const entry of entries) await walk(entry, false);
  return found;
}

export function startDocuments() {
  $("add-page").onsubmit = (event) => {
    event.preventDefault();
    act($("add-page").querySelector("button"), $("documents-error"), async () => {
      const { name } = await post("documents/page", { address: $("page").value.trim() });
      $("page").value = "";
      await loadDocuments();
      say(`Added “${name}”. The team can use it from now on.`);
    });
  };
  $("files").onchange = () => {
    addFiles($("files").files);
    $("files").value = "";
  };
  // A file dropped beside the target would replace this page, so the whole window takes it.
  let depth = 0;
  const withFiles = (handler) => (event) => {
    if (!event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    handler(event);
    $("drop").hidden = depth === 0;
  };
  window.addEventListener("dragenter", withFiles(() => { depth += 1; }));
  window.addEventListener("dragleave", withFiles(() => { depth -= 1; }));
  window.addEventListener("dragover", withFiles(() => {}));
  window.addEventListener("drop", withFiles((event) => {
    depth = 0;
    dropped(event.dataTransfer).then((files) => (files.length ? addFiles(files)
      : say("There is nothing in this folder that the team could read.")));
  }));
}
