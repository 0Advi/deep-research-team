/** Starting the app: signing in, then showing the page that the address asks for.
 *
 *  Addresses: nothing for the first page, #research for the list on it, #<run> for a run and
 *  #<run>/<part> for a part of it. */

import { api, post } from "./api.js";
import { $, act, patch, say, setText } from "./dom.js";
import { loadDocuments, startDocuments } from "./documents.js";
import { duration } from "./format.js";
import { drawRuns, startHome, team } from "./home.js";
import { startIcons } from "./icons.js";
import { announce, onScreen } from "./notify.js";
import { route as line } from "./run/thread.js";
import { closeRun, openRun, startRunPage } from "./run/view.js";
import * as runs from "./runs.js";
import { startSettings } from "./settings.js";

function show(page) {
  for (const main of document.querySelectorAll("main")) main.hidden = main.id !== page;
  $("bar").hidden = page === "sign-in" || page === "trouble";
  $("nav-ask").ariaCurrent = page === "home" ? "page" : null;
}

/* ---------- Signed in ---------- */

async function route() {
  const [id, part] = location.hash.slice(1).split("/");
  const known = () => runs.find(id);
  // It may have been asked in another tab.
  if (id && id !== "research" && !known()) await runs.refresh().catch(() => {});
  if (known()) {
    show("run");
    openRun(known(), part);
    return;
  }
  closeRun();
  show("home");
  onScreen(null, "Research team");
  drawRuns();
  if (id === "research") {
    $("research").scrollIntoView();
    $("research").focus({ preventScroll: true });
    return;
  }
  if (id) say("That research is not here any more.");
  scrollTo(0, 0);
  // On a phone, the field would open the keyboard over the page.
  const field = matchMedia("(pointer: fine)").matches;
  (field ? $("question") : document.querySelector("#home h1")).focus({ preventScroll: true });
}

async function enter() {
  const [info] = await Promise.all([api("info"), runs.refresh(), loadDocuments()]);
  startSettings(info);
  startHome(info);
  startDocuments();
  startRunPage();
  runs.watch((news) => news.forEach(announce));
  addEventListener("hashchange", route);
  // A link to where the address already points changes nothing, but it should still go there.
  addEventListener("click", ({ target }) => {
    const link = target.closest("a[href^='#']");
    if (link && link.hash === location.hash) route();
  });
  // While the page was in the background, runs may have moved on, or the session may be over.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) runs.refresh().catch(() => {});
  });
  setInterval(tick, 1000);
  await route();
}

/** Keep the running times running. */
function tick() {
  if (document.hidden) return;
  for (const node of document.querySelectorAll("time[data-since]")) {
    setText(node, duration((Date.now() - node.dataset.since) / 1000, !("short" in node.dataset)));
  }
}

/* ---------- Signing in ---------- */

function askToSignIn({ can_set_up: first, has_password: ready }) {
  patch($("cast"), line(team({})));
  setText($("sign-in-title"), first ? "Choose a password" : "Sign in");
  setText($("sign-in-button"), first ? "Save password" : "Sign in");
  setText($("sign-in-note"), first ? "Use at least 12 characters. You will need it each time you sign in."
    : ready ? "" : "No password is set yet. Set one on the server: python -m research_team.password");
  const field = $("password");
  field.autocomplete = first ? "new-password" : "current-password";
  if (first) field.minLength = 12;
  const reveal = (visible) => {
    field.type = visible ? "text" : "password";
    setText($("reveal").querySelector("span"), visible ? "Hide" : "Show");
  };
  $("reveal").onclick = () => {
    reveal(field.type === "password");
    field.focus();
  };
  $("sign-in-form").onsubmit = (event) => {
    event.preventDefault();
    act($("sign-in-button"), $("sign-in-error"), async () => {
      await post(first ? "setup" : "session", { password: field.value });
      field.value = "";
      reveal(false);
      await enter();
    });
  };
  show("sign-in");
  field.focus();
}

async function begin() {
  const session = await api("session");
  if (session.signed_in) await enter();
  else askToSignIn(session);
}

startIcons();
$("skip").onclick = () => document.querySelector("main:not([hidden]) h1").focus();
$("retry").onclick = () => location.reload();
try {
  await begin();
} catch (error) {
  setText($("trouble-text"), error.message);
  show("trouble");
}
