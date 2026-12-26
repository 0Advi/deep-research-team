/** The page about models: who of the team works with which one, what is on this computer or could be, and
 *  what a provider has. */

import { api, post, remove } from "./api.js";
import { $, act, confirmed, el, patch, say } from "./dom.js";
import { number, plural, when } from "./format.js";
import { icon, sign } from "./icons.js";
import { choose, fill, pace, refresh, short, watch } from "./models.js";

const LIBRARY = "https://ollama.com/library";
const FITS = {
  good: "Fits this computer well", tight: "Just fits. Close other programs first", "too big": "Too big for this computer",
};
const size = (bytes) => (bytes >= 1e9 ? `${number(Math.round(bytes / 1e8) / 10)}\u00a0GB` : `${number(Math.round(bytes / 1e6))}\u00a0MB`);
const away = (href, text) => el("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
const badge = (name, text, kind = "") => el("span", { class: `badge ${kind}` }, icon(name), text);

let page = null; // what the last answer of the server looked like
let trying = ""; // the model that is being tried out
const lists = {}; // provider -> all its models, once somebody has asked for them

/* ---------- Who works with which model ---------- */

function drawCrew(known) {
  fill($("team-model"), known.team);
  fill($("round-model"), known.researchers, ["", "The same model"]);
}

function saveCrew() {
  act($("team-model"), $("crew-error"), async () => {
    await choose($("team-model").value, $("round-model").value);
    say("Saved. New questions go to these models.");
  });
}

/* ---------- One model ---------- */

/** What trying it out has shown. */
function shown(trial) {
  if (!trial) return null;
  const [real, all] = trial.judged ?? trial.quotes;
  const words = trial.speed && `${number(Math.max(1, Math.round(trial.speed * 0.75)))} words a second`;
  const good = ["Searches on its own", "keeps to the forms", trial.judged ? `judges ${real} of ${plural(all, "sentence")} right`
    : `${real} of ${plural(all, "quote")} word for word`, words].filter(Boolean);
  const bad = [!trial.tools && "It did not search on its own.", !trial.forms && "Its answers did not fit the forms.",
    trial.judged ? real < all - 1 && "It can’t tell which sentences answer a question." : trial.forms && !real && "Its quotes were not in the text."].filter(Boolean);
  return el("p", { class: trial.good ? "tried" : "tried weak", "data-key": "tried" },
    icon(trial.good ? "tick" : "alert"),
    el("span", {}, trial.good ? `${good.join(", ")}.` : `Not good enough for this work. ${bad.join(" ")}`, " ",
      el("span", { class: "quiet-text" }, `Tried out ${when(trial.at).replace(/^[TY]/, (c) => c.toLowerCase())}.`)));
}

/** The buttons of a model that could be used right now, and what is known about it. */
function use(id, known, extra = []) {
  const error = el("p", { class: "error", role: "alert", "data-key": "error" });
  const busy = trying === id, chosen = known.team === id, trial = known.trials[id];
  return [
    shown(trial),
    pace(id) && el("p", { class: "quiet-text", "data-key": "pace" }, `A report took about ${pace(id)}.`),
    el("div", { class: "actions", "data-key": "actions" },
      !chosen && el("button", { type: "button", "data-key": "use", onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
        const sure = trial?.good || pace(id) || await confirmed({
          title: trial ? "Use it all the same?" : "Use it without trying it out?",
          text: trial ? "It did not manage the small task, so reports will most likely fail."
            : "Nobody knows yet whether it can do this work. Trying it out takes a minute or two, a failed report takes longer.",
          yes: "Use it", no: "Not now", calm: true });
        if (!sure) return;
        await choose(id);
        say(`The team works with ${short(id)} from now on.`);
      }) }, icon("team"), "Use it"),
      el("button", { type: "button", class: "quiet", "data-key": "try", "aria-disabled": busy && "true",
        onclick: ({ currentTarget }) => act(currentTarget, error, () => tryOut(id)) },
      icon("test"), busy ? "Trying it out" : "Try it out"),
      extra),
    busy && el("p", { class: "quiet-text", role: "status", "data-key": "busy" }, "It gets one small task. A large model on this computer may take a few minutes for it."),
    error,
  ];
}

async function tryOut(id) {
  trying = id;
  draw();
  try {
    await post("models/trial", { name: id });
  } finally {
    trying = "";
    await refresh();
  }
}

/* ---------- On this computer ---------- */

function here(model, known) {
  const chosen = [known.team === model.id && "The team", known.researchers === model.id && "The researchers"].filter(Boolean);
  const error = el("p", { class: "error", role: "alert", "data-key": "gone" });
  const bin = el("button", { type: "button", class: "quiet delete", "data-key": "bin", onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
    const sure = await confirmed({ title: `Remove ${model.name}?`, text: model.cloud ? "You can add it again at any time."
      : `This frees ${size(model.size)}. To use it again, you would have to download it again.`, yes: "Remove", no: "Keep it" });
    if (!sure) return;
    await remove(`models/local?name=${encodeURIComponent(model.name)}`);
    await refresh();
  }) }, icon("bin"), "Remove");
  return el("li", { class: chosen.length ? "model chosen" : "model", "data-key": model.id },
    el("h3", {}, short(model.id)),
    chosen.length > 0 && badge("tick", `${chosen.join(" and ")} work${chosen.length > 1 || chosen[0] === "The researchers" ? "" : "s"} with it`),
    el("p", { class: "quiet-text" }, model.cloud ? "Runs on Ollama’s own computers" : `${size(model.size)}. ${FITS[model.fit] ?? ""}`),
    model.usable ? use(model.id, known, bin) : [
      el("p", { class: "tried weak" }, icon("alert"), el("span", {}, model.embeds
        ? "Not for writing: it finds passages by their meaning. See the end of this page."
        : model.cloud ? "Ollama’s own computers can’t keep to the forms that the team fills in."
          : "It can’t use tools, so it can’t search. The team needs a model that can.")),
      el("div", { class: "actions" }, bin)],
    error);
}

const fetching = (item) => el("div", { class: "fetching", "data-key": "fetching" },
  item.error ? el("p", { class: "error" }, item.error)
    : [el("progress", { max: item.total || 1, value: item.done, "aria-label": `Download of ${item.name}` }),
      el("p", { class: "quiet-text" }, item.total ? `${size(item.done)} of ${size(item.total)}` : "Getting ready")],
  el("button", { type: "button", class: "quiet", onclick: async () => {
    await remove(`models/downloads?name=${encodeURIComponent(item.name)}`).catch(() => {});
    await refresh();
  } }, icon("cross"), item.error ? "Hide" : "Cancel"));

function download(name, button, error) {
  return act(button, error, async () => {
    await post("models/downloads", { name });
    await refresh();
  });
}

/** One that could be downloaded. */
function offer(model, known) {
  const item = known.downloads.find(({ name }) => name === model.name);
  const error = el("p", { class: "error", role: "alert", "data-key": "error" });
  return el("li", { class: "model offer", "data-key": `offer-${model.name}` },
    el("h3", {}, short(`ollama:${model.name}`)),
    el("p", {}, model.about),
    el("p", { class: "quiet-text" }, `${size(model.size)}. ${FITS[model.fit] ?? ""}`),
    item ? fetching(item) : model.outdated
      ? el("p", { class: "quiet-text", "data-key": "old" }, `Needs Ollama ${model.needs} or newer.`)
      : el("div", { class: "actions", "data-key": "get" },
        el("button", { type: "button", onclick: ({ currentTarget }) => download(model.name, currentTarget, error) }, icon("save"), "Download")),
    error);
}

function drawLocal(known) {
  const { local, suggested, downloads, memory } = known;
  setHidden("ollama-off", local.running);
  setHidden("local-list", !local.running);
  $("memory").textContent = memory ? ` This one has ${Math.round(memory / 2 ** 30)} GB of memory.` : "";
  if (!local.running) {
    const error = el("p", { class: "error", role: "alert" });
    patch($("ollama-off"), local.installed
      ? [el("p", {}, "Ollama runs the models on this computer. It is not running right now."),
        el("button", { type: "button", class: "primary", onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
          await post("models/ollama");
          await refresh();
        }) }, icon("go"), "Start Ollama")]
      : el("p", {}, "To run models on this computer, install ", away("https://ollama.com/download", "Ollama"),
        ". It is free. Then come back here."), error);
    return;
  }
  const offers = suggested.filter(({ fit }) => fit !== "too big");
  const others = downloads.filter(({ name }) => !suggested.some((one) => one.name === name));
  patch($("installed"), local.models.map((model) => here(model, known)),
    others.map((item) => el("li", { class: "model offer", "data-key": `get-${item.name}` }, el("h3", {}, item.name), fetching(item))));
  setHidden("none-yet", local.models.length + others.length > 0);
  // Those that can be downloaded right away come first.
  patch($("offers"), offers.toSorted((a, b) => a.outdated - b.outdated).map((model) => offer(model, known)));
  setHidden("offers-title", !offers.length);
  const old = offers.some(({ outdated }) => outdated);
  setHidden("outdated", !old);
  if (old) {
    patch($("outdated"), icon("alert"), el("span", {}, `Your Ollama is version ${local.version}. Some of these need a newer one. `,
      local.update ? ["To update it, run ", el("code", {}, local.update), " in the Terminal, then start Ollama again."]
        : ["Get it from ", away("https://ollama.com/download", "ollama.com"), "."]));
  }
}

/* ---------- From a provider ---------- */

function connect(provider) {
  const error = el("p", { class: "error", role: "alert", "data-key": "error" }), own = provider.id === "own";
  const go = el("button", { class: "primary" }, icon("tick"), own ? "Connect" : "Save the key");
  return el("form", { class: "connect", "data-key": "connect", onsubmit: (event) => {
    event.preventDefault();
    const { key, address } = event.currentTarget.elements;
    act(event.submitter ?? go, error, async () => {
      await api(`models/providers/${provider.id}`, { method: "PUT", json: { key: key.value, address: address?.value ?? "" } });
      key.value = "";
      await refresh();
      say(`${provider.name} is ready. Now choose one of its models.`);
    });
  } },
  own && [el("label", { for: "own-address" }, "Address of its API"),
    el("input", { id: "own-address", name: "address", type: "text", required: true, autocomplete: "off", spellcheck: "false",
      placeholder: "http://localhost:1234/v1" })],
  el("label", { for: `key-${provider.id}` }, own ? "Key, if it asks for one" : "Your key"),
  el("input", { id: `key-${provider.id}`, name: "key", type: "password", required: !own, autocomplete: "off", spellcheck: "false" }),
  el("p", { class: "quiet-text" }, provider.key_page && [away(provider.key_page, "Make a key"), ". "],
    "It is kept in this app’s data folder and only sent to ", own ? "this address." : `${provider.name}.`),
  el("div", { class: "actions" }, go),
  error);
}

/** Its models, a way to more of them, and a way to forget it. */
function connected(provider, known) {
  const error = el("p", { class: "error", role: "alert", "data-key": "error" });
  const all = lists[provider.id], names = provider.models.map(({ name }) => name);
  return [
    el("ul", { class: "of-provider", "data-key": "models" }, provider.models.map(({ id, name }) =>
      el("li", { class: known.team === id ? "model chosen" : "model", "data-key": id }, el("h4", {}, name), use(id, known)))),
    provider.id !== "demo" && el("form", { class: "join", "data-key": "more", onsubmit: (event) => {
      event.preventDefault();
      const field = event.currentTarget.elements.name;
      act(event.submitter, error, async () => {
        await post(`models/providers/${provider.id}/models`, { name: field.value.trim() });
        field.value = "";
        await refresh();
      });
    } },
    el("label", { class: "sr", for: `more-${provider.id}` }, `Another model from ${provider.name}`),
    el("input", { id: `more-${provider.id}`, name: "name", type: "text", required: true, autocomplete: "off", spellcheck: "false",
      placeholder: "Another model", list: `all-${provider.id}`, onclick: () => load(provider.id) }),
    el("datalist", { id: `all-${provider.id}` }, (all ?? []).filter((name) => !names.includes(name)).map((name) => el("option", { value: name }))),
    el("button", {}, icon("add"), "Add")),
    provider.saved && el("div", { class: "actions", "data-key": "leave" }, el("button", { type: "button", class: "quiet",
      onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
        await remove(`models/providers/${provider.id}`);
        await refresh();
      }) }, icon("cross"), provider.id === "own" ? "Disconnect" : "Forget the key")),
    !provider.saved && provider.key_page && el("p", { class: "quiet-text", "data-key": "env" }, "The key comes from your .env file."),
    error,
  ];
}

async function load(provider) {
  if (lists[provider]) return;
  lists[provider] = [];
  lists[provider] = await api(`models/providers/${provider}`).catch(() => null) ?? undefined;
  draw();
}

function drawProviders(known) {
  $("share").checked = known.share_documents;
  patch($("providers"), known.providers.filter(({ id }) => id !== "demo").map((provider) =>
    el("li", { "data-key": provider.id }, el("details", { name: "providers", open: provider.ready && known.team.startsWith(`${provider.id}:`) },
      el("summary", {}, el("strong", {}, provider.name), provider.free && badge("tick", "Free to begin with"),
        provider.ready && badge("tick", "Ready")),
      el("div", { class: "provider" }, el("p", {}, provider.about),
        provider.ready ? connected(provider, known) : connect(provider))))));
}

/* ---------- Finding passages by meaning ---------- */

function drawMeaning(known) {
  const able = known.local.models.filter(({ embeds }) => embeds).map(({ name }) => [`ollama:${name}`, name]);
  if (known.meaning && !able.some(([id]) => id === known.meaning)) able.push([known.meaning, short(known.meaning)]);
  patch($("meaning-model"), [["", "By words only"], ...able].map(([value, text]) => el("option", { value }, text)));
  $("meaning-model").value = known.meaning;
  const offers = known.embedders.filter(({ name }) => !able.some(([, one]) => one === name));
  patch($("meaning-offers"), offers.map((model) => offer(model, known)));
}

/* ---------- The page ---------- */

function setHidden(id, hidden) { $(id).hidden = hidden; }

function draw(known = page) {
  page = known;
  if (!known || $("models").hidden) return;
  drawCrew(known);
  drawLocal(known);
  drawProviders(known);
  drawMeaning(known);
  setHidden("models-loading", true);
  setHidden("models-body", false);
}

export function showModels() {
  draw();
  refresh().catch(({ message }) => say(message));
}

export function startModelsPage() {
  watch(draw);
  for (const id of ["team-model", "round-model"]) $(id).onchange = saveCrew;
  $("library").href = LIBRARY;
  $("get").onsubmit = (event) => {
    event.preventDefault();
    download($("get-name").value, $("get-button"), $("get-error")).then(() => {
      if (!$("get-error").textContent) $("get-name").value = "";
    });
  };
  $("meaning-model").onchange = () => act($("meaning-model"), $("meaning-error"), async () => {
    const team = $("meaning-model").value;
    try {
      await api("models/meaning", { method: "PUT", json: { team } });
      say(team ? "Your documents are searched by meaning from now on." : "Your documents are searched by words from now on.");
    } finally {
      await refresh();
    }
  });
  $("share").onchange = () => act($("share"), $("share-error"), async () => {
    const share = $("share").checked;
    try {
      await api("models/documents", { method: "PUT", json: { share } });
    } finally {
      await refresh();
    }
  });
  patch($("team-signs"), ["plan", "review", "judge", "write", "check"].map((kind) => sign(kind)));
  patch($("round-signs"), [1, 2, 3, 4].map((n) => sign("round", "done", n)));
}
