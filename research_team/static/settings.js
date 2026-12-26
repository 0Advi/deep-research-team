/** The settings panel: theme, notifications, kept pages, the app in the Dock, the model in use, signing out. */

import { api, post, remove, signOut } from "./api.js";
import { $, act, confirmed, el, patch, setText } from "./dom.js";
import { plural, published } from "./format.js";
import { icon } from "./icons.js";
import * as models from "./models.js";
import { cross } from "./motion.js";
import * as notify from "./notify.js";

const NOTIFY_NOTES = {
  off: "For when you are in another tab or program.",
  on: "You will hear when it is your turn and when a report is ready.",
  blocked: "Your browser blocks them for this page. You can allow them in its settings for this site.",
  missing: "This browser can’t show them. The tab’s title and icon still change.",
};

function drawNotify() {
  const state = notify.state();
  $("notify").checked = state === "on";
  $("notify").disabled = state === "blocked" || state === "missing";
  setText($("notify-note"), NOTIFY_NOTES[state]);
}

/** How many pages were kept, and how much room they take. */
function drawShelf(shelf) {
  $("shelf-box").hidden = !shelf;
  if (!shelf) return;
  const room = shelf.characters / 1e6;
  setText($("shelf-note"), shelf.pages ? `${plural(shelf.pages, "page")}, ${room < 0.1 ? "less than 0.1" : room.toFixed(1)} MB` : "None so far.");
  $("empty-shelf").hidden = !shelf.pages;
}

/** The keys for other programs. A new one is shown only once, because the server keeps no more than its hash. */
function startKeys() {
  const error = $("settings-error");
  const read = async () => {
    const list = await api("keys");
    $("keys-box").hidden = false;
    patch($("keys"), list.map(({ id, name, made, used }) => el("li", { "data-key": id },
      el("span", {}, el("strong", { dir: "auto" }, name), " ", el("span", { class: "quiet-text" }, used ? `last used ${published(used)}` : `made ${published(made.slice(0, 10))}, not used yet`)),
      el("button", { type: "button", class: "quiet", "aria-label": `Take back the key for ${name}`, onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
        const sure = await confirmed({ title: `Take back the key for ${name}?`, text: "Whatever uses it can’t reach the team any more. You can make a new one at any time.", yes: "Take it back", no: "Keep it" });
        if (!sure) return;
        await remove(`keys/${id}`);
        patch($("new-key"));
        await read();
      }) }, "Take back"))));
  };
  $("make-key").onsubmit = (event) => {
    event.preventDefault();
    act($("make-key").querySelector("button"), error, async () => {
      const { key } = await post("keys", { name: $("key-name").value });
      $("key-name").value = "";
      const field = el("input", { type: "text", readonly: true, value: key, "aria-label": "The new key", onfocus: ({ target }) => target.select() });
      patch($("new-key"), el("p", {}, el("strong", {}, "Here is the key. "), "Copy it now, because it is not shown again."),
        el("div", { class: "join" }, field, navigator.clipboard && el("button", { type: "button", onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
          await navigator.clipboard.writeText(key);
          patch(currentTarget, icon("tick"), "Copied");
        }) }, icon("copy"), "Copy")));
      await read();
    });
  };
  read().catch(() => {}); // then the box stays hidden
}

/** A window of its own with an icon in the Dock. Chrome offers that to the page, and other browsers have a menu for it. */
function startApp() {
  let offer = null;
  const mine = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone, agent = navigator.userAgent;
  const draw = () => {
    const how = offer ? "Opens in a window of its own. Its icon shows when something waits for you."
      : /Macintosh/.test(agent) && /Version\/\d+.*Safari/.test(agent) ? "In Safari: File, then Add to Dock. Its icon shows when something waits for you." : "";
    setText($("app-note"), how);
    $("app-box").hidden = mine() || !how;
    $("install").hidden = !offer;
  };
  addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault(); // it is offered here, and not in the middle of something else
    offer = event;
    draw();
  });
  addEventListener("appinstalled", () => { offer = null; draw(); });
  $("install").onclick = () => offer.prompt();
  draw();
}

export function startSettings() {
  models.watch(({ team, researchers }) => setText($("model-now"), team.startsWith("demo:") ? "Demo mode, no AI."
    : `${models.short(team)}${researchers ? `, with ${models.short(researchers)} for the researchers` : ""}.`));

  const theme = localStorage.getItem("theme") ?? "";
  for (const choice of document.querySelectorAll("[name=theme]")) {
    choice.checked = choice.value === theme;
    choice.onchange = () => {
      if (choice.value) localStorage.setItem("theme", choice.value);
      else localStorage.removeItem("theme");
      cross(() => { document.documentElement.dataset.theme = choice.value; });
    };
  }

  $("notify").onchange = async () => {
    await notify.turn($("notify").checked);
    drawNotify();
  };
  drawNotify();

  const read = () => api("settings").then(({ awake, can_stay_awake: possible, shelf }) => {
    $("awake-box").hidden = !possible;
    $("awake").checked = awake;
    drawShelf(shelf);
  }).catch(() => {}); // then these stay hidden
  read();
  $("settings").addEventListener("toggle", ({ newState }) => { if (newState === "open") read(); });
  $("empty-shelf").onclick = () => act($("empty-shelf"), $("settings-error"), async () => {
    const sure = await confirmed({
      title: "Throw away the kept pages?",
      text: "Reports keep their text, their sources and their quotes. Only the whole pages go, and the team reads them anew when it needs them.",
      yes: "Throw them away", no: "Keep them",
    });
    if (!sure) return;
    await remove("shelf");
    await read();
  });
  startKeys();
  startApp();
  $("awake").onchange = () => act($("awake"), $("settings-error"), () =>
    api("settings", { method: "PUT", json: { awake: $("awake").checked } }));

  $("sign-out").onclick = () => act($("sign-out"), $("settings-error"), signOut);
}
