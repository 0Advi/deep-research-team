/** The settings panel: theme, notifications, kept pages, the app in the Dock, the model in use, signing out. */

import { api, remove, signOut } from "./api.js";
import { $, act, confirmed, setText } from "./dom.js";
import { plural } from "./format.js";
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
  startApp();
  $("awake").onchange = () => act($("awake"), $("settings-error"), () =>
    api("settings", { method: "PUT", json: { awake: $("awake").checked } }));

  $("sign-out").onclick = () => act($("sign-out"), $("settings-error"), signOut);
}
