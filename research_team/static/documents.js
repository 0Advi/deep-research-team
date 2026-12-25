/** The reader's own files: listing them, adding several at once, dropping them anywhere, removing. */

import { api, remove } from "./api.js";
import { $, act, confirmed, el, patch, say } from "./dom.js";
import { plural } from "./format.js";
import { icon } from "./icons.js";
import { glide } from "./motion.js";

const MAX_BYTES = 20_000_000;
let documents = [];
let adding = []; // [{ name, error }], where `error` is empty while the file is on its way

export async function loadDocuments() {
  documents = await api("documents");
  draw();
}

const draw = () => glide($("documents"), () => {
  patch($("documents"),
    documents.map((doc) => el("li", { "data-key": doc.id },
      el("span", { dir: "auto" }, doc.name),
      el("button", { type: "button", class: "quiet", "aria-label": `Remove ${doc.name}`,
        onclick: (event) => take(event.currentTarget, doc) }, icon("cross"), "Remove"))),
    adding.map(({ name, error }, i) => el("li", { "data-key": `new-${i}`, class: error ? "error" : "note" },
      el("span", {}, error ? `${name} was not added. ${error}` : `Adding ${name}`),
      error && el("button", { type: "button", class: "quiet", onclick: () => {
        adding = adding.filter((file) => file.name !== name);
        draw();
      } }, "Hide"))));
});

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
    throw new Error("It can’t be read. If it is a folder, add the files inside it.");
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

export function startDocuments() {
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
    addFiles(event.dataTransfer.files);
  }));
}
