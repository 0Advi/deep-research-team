/** The settings panel: theme, notifications, the model in use, signing out. */

import { api, signOut } from "./api.js";
import { $, act, setText } from "./dom.js";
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

  api("settings").then(({ awake, can_stay_awake: possible }) => {
    $("awake-box").hidden = !possible;
    $("awake").checked = awake;
  }).catch(() => {}); // then the choice stays hidden
  $("awake").onchange = () => act($("awake"), $("settings-error"), () =>
    api("settings", { method: "PUT", json: { awake: $("awake").checked } }));

  $("sign-out").onclick = () => act($("sign-out"), $("settings-error"), signOut);
}
