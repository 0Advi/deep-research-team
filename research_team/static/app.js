/** Starting the app: signing in, then showing the page that the address asks for.
 *
 *  Addresses: nothing for the first page, #research for the list on it, #documents/<id> for a document there, #models
 *  for the models, #<run> for a run and #<run>/<part> for a part of it. */

import { api, post } from "./api.js";
import { $, act, patch, say, setText } from "./dom.js";
import { commands } from "./commands.js";
import { loadDocuments, showDocument, startDocuments } from "./documents.js";
import { duration } from "./format.js";
import { asked, nextQuestion, startHome, team } from "./home.js";
import { startIcons } from "./icons.js";
import { startKin } from "./kin.js";
import { current, drawRuns, questionOf, startList } from "./list.js";
import { showModels, startModelsPage } from "./models-page.js";
import * as models from "./models.js";
import { cross } from "./motion.js";
import { announce, badge, onScreen } from "./notify.js";
import { startPalette } from "./palette.js";
import { moveBars } from "./run/forecast.js";
import { route as line } from "./run/thread.js";
import { closeRun, isOpen, openRun, startRunPage } from "./run/view.js";
import * as runs from "./runs.js";
import { startSettings } from "./settings.js";
import { unread } from "./unread.js";

let page = ""; // the one on screen
let left = null; // how the first page was left: { id, y }, the run on screen since then and how far down that was

function show(next) {
  page = next;
  for (const main of document.querySelectorAll("main")) main.hidden = main.id !== page;
  $("bar").hidden = page === "sign-in" || page === "trouble";
  $("nav-ask").ariaCurrent = page === "home" ? "page" : null;
  $("nav-models").ariaCurrent = page === "models" ? "page" : null;
}

/* ---------- Signed in ---------- */

/** Show what the address asks for. `anew` if a link to where the address already points was pressed. */
async function route(anew = false) {
  const [id, part] = location.hash.slice(1).split("/");
  const known = () => runs.find(id);
  // It may have been asked in another tab.
  if (id && !["research", "documents", "models"].includes(id) && !known()) await runs.refresh().catch(() => {});
  // The browser keeps a note for each step of its history, so a step back can be told from a new visit.
  const again = !anew && Boolean(history.state?.seen);
  history.replaceState({ seen: true }, "");
  if ($("settings").matches(":popover-open")) $("settings").hidePopover(); // one of its links was pressed
  if (id === "models") {
    if (page === "home") left = { ...left, y: scrollY };
    const open = () => {
      closeRun();
      show("models");
      onScreen(null, "Models – Research team");
      showModels();
      scrollTo(0, 0);
      document.querySelector("#models h1").focus({ preventScroll: true });
    };
    if (page && page !== "models") cross(open, { from: page === "run" ? $("title") : null });
    else open();
    return;
  }
  if (known()) {
    left = { id, y: page === "home" ? scrollY : left?.y ?? 0 };
    const open = () => {
      show("run");
      nextQuestion();
      return openRun(known(), part);
    };
    // The question that was pressed, or just asked, becomes the title of the run.
    if (page && !isOpen(id)) cross(open, { from: page === "home" ? asked() ?? questionOf(id) : page === "run" ? $("title") : null, to: () => $("title") });
    else open();
    return;
  }
  const run = page === "run";
  const home = () => {
    closeRun();
    show("home");
    onScreen(null, "Research team");
    drawRuns();
    arrive(id, again, run && (again || id === "research"));
    if (id === "documents") showDocument(part);
  };
  if (page && page !== "home") cross(home, { from: run ? $("title") : null, to: () => run && left && questionOf(left.id) });
  else home();
}

/** Go to the right place on the first page: the field, the list, or, coming `back`, where you left it. With
 *  `toEntry`, the entry of the run that you come from is in sight and has the focus. */
function arrive(id, back, toEntry) {
  if (id && !["research", "documents"].includes(id)) say("That research is not here any more.");
  const entry = toEntry && $("runs").querySelector(`[data-key="${CSS.escape(left.id)}"] a`);
  if (back && left) scrollTo(0, left.y);
  else if (id === "research") $("research").scrollIntoView();
  else scrollTo(0, 0);
  if (entry) {
    if (!questionOf(left.id)) entry.scrollIntoView({ block: "center" });
    return entry.focus({ preventScroll: true });
  }
  if (id === "research") return $("research").focus({ preventScroll: true });
  // On a phone, the field would open the keyboard over the page.
  const field = matchMedia("(pointer: fine)").matches;
  (field ? $("question") : document.querySelector("#home h1")).focus({ preventScroll: true });
}

async function enter() {
  await Promise.all([runs.refresh(), loadDocuments()]);
  models.refresh().catch(() => {}); // Ollama may take a moment, and nothing has to wait for it
  startSettings();
  startHome();
  startModelsPage();
  startList();
  startKin();
  startDocuments();
  startRunPage();
  startPalette(commands);
  runs.watch((news) => {
    news.forEach(announce);
    badge(current(runs.all(), unread(runs.all())).filter(({ status }) => ["waiting", "done"].includes(status)).length);
  });
  history.scrollRestoration = "manual"; // the page does it itself, once the list is back
  addEventListener("hashchange", () => route());
  // A link to where the address already points changes nothing, but it should still go there.
  addEventListener("click", ({ target }) => {
    const link = target.closest("a[href^='#']");
    if (link && link.hash === location.hash) route(true);
  });
  // While the page was in the background, runs may have moved on, or the session may be over.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) runs.refresh().catch(() => {});
  });
  setInterval(tick, 1000);
  await route();
}

let ticks = 0;
/** Keep the running times running. */
function tick() {
  if (document.hidden) return;
  if ((ticks += 1) % 5 === 0) moveBars();
  for (const node of document.querySelectorAll("time[data-since]")) {
    setText(node, duration((Date.now() - node.dataset.since) / 1000, !("short" in node.dataset)));
  }
}

/* ---------- Signing in ---------- */

/** Sign in, or save the `first` password. If that was done in another window in the meantime, the same password
 *  signs in here too. For any other one, this becomes the form to sign in with. */
async function signIn(password, first) {
  try {
    await post(first ? "setup" : "session", { password });
  } catch (problem) {
    if (!first || !(await api("session")).has_password) throw problem;
    await post("session", { password }).catch(() => {
      askToSignIn({ has_password: true });
      throw problem;
    });
  }
}

function askToSignIn({ can_set_up: first, has_password: ready }) {
  patch($("cast"), line(team({}).filter(({ off }) => !off), true));
  setText($("sign-in-title"), first ? "Choose a password" : "Sign in");
  setText($("sign-in-button"), first ? "Save password" : "Sign in");
  setText($("sign-in-note"), first ? "Use at least 12 characters. You will need it each time you sign in."
    : ready ? "" : "No password is set yet. Set one on the server: python -m research_team.password");
  const field = $("password");
  field.autocomplete = first ? "new-password" : "current-password";
  field.minLength = first ? 12 : 0;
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
      await signIn(field.value, first);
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
