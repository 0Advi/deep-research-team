/** The page of one run: its stream of events, and the panels that draw it. */

import { post } from "../api.js";
import { $, act, el, patch, say, setText } from "../dom.js";
import { duration, number, plural, when } from "../format.js";
import { icon, sign } from "../icons.js";
import { keepKin, markKin } from "../kin.js";
import { remember } from "../live.js";
import { picker, short } from "../models.js";
import { cross } from "../motion.js";
import { onScreen } from "../notify.js";
import * as runs from "../runs.js";
import { inWords } from "../scope.js";
import { actions } from "./actions.js";
import { again } from "./again.js";
import { choose } from "./choose.js";
import { follow } from "./follow.js";
import { plan } from "./plan.js";
import { report } from "./report.js";
import { headline, stages } from "./stages.js";
import { blank, reducers, waitsFor, worked } from "./state.js";
import { contents, parts, pieces, thread } from "./thread.js";
import { silence } from "./listen.js";
import { reusable, version } from "./version.js";
import { work } from "./work.js";

/** What the sheet of a run shows below its title, from top to bottom.
 *
 *  To add a panel, write a function that takes the run and returns nodes, or null to show nothing,
 *  and add it here. It is called after every event. Only the differences reach the page, so whatever
 *  the reader has open, typed or selected stays. A node that a panel keeps between calls and looks
 *  after itself, such as a form, needs a `data-key` that no other node ever has. */
const PANELS = { notice, plan, choose, report, follow, version, again, work };

const RESTING = new Set(["done", "failed", "stopped"]);
const QUIET = 400; // ms without a message, after which the past has been told and news begins
const PATIENCE = 150; // ms that opening a run waits for its log, so that the page can turn straight to it

// Run id -> what this tab knows about it. Coming back to a run fills the same object again, because its
// forms, and an answer that is still on its way, hold on to it.
const opened = new Map();
let run = null; // what the events say so far
let source, live, settling, retry; // the stream
let hold = 0; // draw nothing until this many events are back, after connecting again
let target = ""; // the part of the page to go to once it is there
let opening = () => {}; // to call once there is something to see
let told = false; // the past is on the page, so whatever comes in now is news
let scene = ""; // what the page is about at the moment
let crossing = false; // the page is about to cross over to the next scene, and then draws whatever has come in

/* ---------- The stream ---------- */

/** Whether the page shows this run already. */
export const isOpen = (id) => run?.id === id;

/** Show a run, or another part of the one on the page. The promise is kept once there is something to see,
 *  or after a short while. */
export async function openRun(listed, part = "") {
  if (isOpen(listed.id)) return goTo(part);
  closeRun();
  run = fresh(listed);
  target = part;
  runs.setStreaming(run.id);
  connect(listed);
  header(); // at once, because the title gets the focus, and news about this run is no news here
  flush();
  scrollTo(0, 0);
  if (!part) focusTitle();
  await new Promise((resolve) => { opening = resolve; setTimeout(resolve, PATIENCE); });
}

/** An empty run, ready to be filled from its log. Only a question that is being answered stays. */
function fresh(listed) {
  const known = opened.get(listed.id) ?? {};
  opened.set(listed.id, known);
  return Object.assign(known, blank(listed), { asking: known.asking ?? null });
}

export function closeRun() {
  if (!run) return;
  disconnect();
  silence();
  if (run.status === "running") remember(run); // for its entry in the list
  run = null;
  hold = 0;
  told = false;
  scene = "";
  $("run").classList.remove("fresh");
  view.note = null;
  view.here = "";
  toggleRail(false);
  runs.setStreaming(null);
  for (const name of Object.keys(PANELS)) patch($(name));
  setText($("run-error"), "");
}

function disconnect() {
  source?.close();
  clearTimeout(settling);
  clearTimeout(retry);
}

function connect(listed) {
  const mine = run;
  const settle = () => {
    clearTimeout(settling);
    // A run that rests has only a past.
    if (!live && !RESTING.has(listed.status)) settling = setTimeout(caughtUp, QUIET);
  };
  live = false;
  source = new EventSource(`/api/runs/${run.id}/events`);
  source.onopen = () => {
    live = false; // what was missed while the connection was gone comes first
    if (mine.offline) setText($("run-error"), ""); // which most likely said that the server is gone
    mine.offline = false;
    settle();
    draw();
  };
  source.onmessage = ({ data, lastEventId }) => {
    const event = JSON.parse(data);
    if (event.type === "draft") {
      reducers.draft(mine, event);
      return draw("text");
    }
    mine.events = Number(lastEventId);
    reducers[event.type]?.(mine, event, event.at && event.at * 1000);
    if (live && event.type === "status") tellList(mine);
    settle();
    draw();
  };
  source.addEventListener("end", async () => {
    source.close();
    if (!RESTING.has(mine.status)) {
      // The server went down in the middle of the work, so the log has no ending.
      try {
        await runs.refresh();
      } catch {
        return reach(mine);
      }
      if (run !== mine) return;
      reducers.status(mine, { status: runs.find(mine.id)?.status ?? "stopped" });
      mine.cut = mine.status === "stopped";
    }
    caughtUp();
    view.draw(); // at once: that was all
  });
  source.onerror = () => {
    mine.offline = true;
    draw();
    if (source.readyState === EventSource.CLOSED) reach(mine);
  };
}

/** The past has been told. From here on, events are news. */
function caughtUp() {
  clearTimeout(settling);
  live = true;
  hold = 0;
  tellList(run);
  if (target) setTimeout(() => { goTo(target); target = ""; }, 60);
}

/** The list of all runs learns from this page how the run is doing. */
const tellList = (mine) => runs.setStatus(mine.id, mine.status, waitsFor(mine) || null);

/** Start the stream over. The page stays as it is until the events are back to where they were. */
function reconnect() {
  const listed = runs.find(run.id);
  disconnect();
  hold = run.events;
  fresh(listed);
  connect(listed);
}

/** The server refused the stream. The session may be over, the run may be gone, or the server may
 *  have trouble. Asking for the list tells which, and signs out if it is the first. */
function reach(mine) {
  clearTimeout(retry);
  retry = setTimeout(async () => {
    try {
      await runs.refresh();
    } catch {
      return reach(mine);
    }
    if (run === mine && runs.find(mine.id)) reconnect();
  }, 2000);
}

/** Follow what happens to this run elsewhere: in the list, or in another tab. */
function keepUp() {
  for (const id of opened.keys()) if (!runs.find(id)) opened.delete(id);
  if (!run) return;
  const listed = runs.find(run.id);
  if (!listed) {
    location.hash = "research";
    say("The research was deleted.");
  } else if (live && RESTING.has(run.status) && !RESTING.has(listed.status)) {
    reconnect(); // the work goes on, and the stream had ended with it
  }
}

/* ---------- Drawing ---------- */

/** What panels can use besides the run itself. */
const view = {
  note: null, // the open citation: { scope, row, n, statement }
  here: "", // the part of the report in view
  draw: () => { draw(); flush(); },
  /** Open the note of a citation. The same again, or null, closes it. */
  toggleNote(note) {
    const last = view.note;
    const cite = document.querySelector(".cite[aria-expanded=true]");
    const same = note && last && ["scope", "row", "n"].every((key) => note[key] === last[key]);
    view.note = same ? null : note;
    draw();
    flush();
    if (!note) cite?.focus({ preventScroll: true });
  },
};

let timer, everything;

/** Draw soon. New draft text comes many times a second, and only the report shows it. */
function draw(what) {
  everything ||= what !== "text";
  timer ??= setTimeout(flush, 60);
}

function flush() {
  clearTimeout(timer);
  timer = null;
  if (!run || run.events < hold) return;
  hold = 0;
  if (crossing) return;
  // When the page gets another subject while you look, it crosses over. For the report that takes a little
  // longer, because it is the moment that everyone waited for.
  const next = subject();
  crossing = told && next !== scene;
  scene = next;
  if (!crossing) return paint();
  const fresh = scene === "report";
  $("run").classList.toggle("fresh", fresh);
  cross(paint, { slowly: fresh });
}

/** What the page is about: the report, a decision, why nothing goes on, the draft, or the team at work, and
 *  there it matters how many of the researchers have come back. */
function subject() {
  if (run.report !== null) return "report";
  if (RESTING.has(run.status)) return run.status;
  return waitsFor(run) || (run.text || run.before ? "draft"
    : `work-${Object.values(run.lanes).filter((lane) => lane.findings).length}`);
}

function paint() {
  crossing = false;
  if (!run) return;
  const focused = document.activeElement;
  const names = everything ? Object.keys(PANELS) : ["report"];
  if (everything) header();
  everything = false;
  $("run").classList.toggle("news", told); // for the styles: news is seen to arrive, the past is simply there
  rail();
  steadily(() => {
    for (const name of names) {
      let nodes = null;
      try {
        nodes = PANELS[name](run, view);
      } catch (error) {
        reportError(error); // to the console, while the other panels go on
      }
      $(name).hidden = !nodes;
      patch($(name), nodes ?? []);
    }
    const { classList } = $("run");
    classList.toggle("loading", !run.events);
    // While the team works and there is nothing to read yet, its work is the page.
    classList.toggle("at-work", run.status === "running" && $("report").hidden);
  });
  told = live;
  follows();
  markKin();
  // What had the focus may be gone, such as the button that started the next step.
  if (!focused.isConnected) focusTitle();
  if (run.events) opening();
}

const focusTitle = () => $("title").focus({ preventScroll: true });

/** Keep what the reader looks at in place while something above it grows. Most browsers do this on
 *  their own; Safari does not. */
function steadily(change) {
  const spot = !CSS.supports("overflow-anchor", "auto") && scrollY > 0
    && document.elementFromPoint(innerWidth / 2, innerHeight / 3)?.closest("[data-key]");
  const before = spot && spot.getBoundingClientRect().top;
  change();
  if (spot && spot.isConnected) scrollBy(0, spot.getBoundingClientRect().top - before);
}

function header() {
  const { question } = run;
  setText($("title"), question);
  $("title").dataset.size = question.length < 90 ? "large" : question.length < 220 ? "medium" : "small";
  $("run").classList.toggle("ready", run.report !== null);
  patch($("byline"), byline());
  patch($("actions"), actions(run, view, $("run-error")));
  const news = run.status === "done" ? "" : `${headline(run).split(/[:,]/)[0]}: `;
  onScreen(run.id, `${news}${question.slice(0, 120)} – Research team`);
}

function byline() {
  const names = [...run.earlier, run.model].map((name) => short(name.replace(": ", ":")));
  const how = names.length === 1 && names[0] === "demo mode" ? "in demo mode" : `with ${names.join(", then ")}`;
  const date = when(run.created);
  const asked = `Asked ${/day at /.test(date) ? date[0].toLowerCase() + date.slice(1) : `on ${date}`}, ${how}. `;
  const earlier = run.from ?? run.again ?? run.options.follows;
  const relation = earlier && [run.from ? "A new version of " : run.again ? "Looks again at " : "Follows up on ",
    runs.find(earlier) ? el("a", { href: `#${earlier}` }, "earlier research") : "earlier research", ". "];
  const facts = run.status === "done" && [
    run.sources.length > 0 && plural(run.sources.length, "source"),
    run.seconds > 0 && `${duration(run.seconds)} of work`,
    run.tokens > 0 && `${number(run.tokens)} tokens`,
  ].filter(Boolean);
  return [asked, inWords(run.options), relation, facts?.length > 0 && `${facts.join(", ")}.`];
}

function rail() {
  const list = stages(run);
  const now = list.find(({ state }) => state !== "done");
  patch($("who-now"), run.offline ? sign("rest", "failed") : now ? sign(now.kind, now.state) : sign("tick"));
  patch($("progress"), pieces(list));
  setText($("status"), run.offline ? "Connection lost. Trying again"
    : headline(run).replace(/\d+ of \d+ done/, (count) => count.replaceAll(" ", "\u00a0"))); // stays on one line
  $("status").dataset.state = run.offline ? "offline" : run.status;
  const seconds = worked(run);
  patch($("elapsed"), run.status === "done" ? "" : run.status !== "running" ? (seconds > 0 ? `${duration(seconds)} of work` : "")
    : seconds === null ? ["Asked ", el("time", { "data-since": Date.parse(run.created), "data-short": true },
      duration((Date.now() - Date.parse(run.created)) / 1000)), " ago"]
      : el("time", { "data-since": Math.round(Date.now() - seconds * 1000) }, duration(seconds, true)));
  const links = contents(run, view.here);
  $("contents").hidden = !links;
  patch($("contents-list"), links ?? []);
  setText($("rail-toggle"), links ? "Contents" : "The team");
  patch($("thread"), thread(run, list));
}

/** Why the run waits for others, and the way past them. */
function waits() {
  const error = el("p", { class: "error", role: "alert" });
  const press = (name, label, path, props) => el("button", { type: "button", ...props,
    onclick: ({ currentTarget }) => act(currentTarget, error, () => post(`runs/${run.id}/${path}`)) }, icon(name), label);
  return el("div", { class: "notice", "data-key": "queued" },
    sign("rest", "todo"),
    el("h2", {}, `${runs.inLine(runs.find(run.id))}`),
    el("p", {}, "The model on this computer does one research at a time, because two would slow each other down. "
      + "This one begins on its own when those before it are done, or wait for you."),
    el("div", { class: "actions" }, press("go", "Begin now", "start"), press("cross", "Take it out of the line", "stop", { class: "quiet" })),
    error);
}

/** Why the run rests, and the way to go on. */
function notice() {
  if (run.status === "queued") return waits();
  if (run.status !== "stopped" && run.status !== "failed") return null;
  const error = el("p", { class: "error", role: "alert" });
  const failed = run.status === "failed";
  const model = picker(`resume-${run.id}`, run.model.replace(": ", ":"), "Model to continue with");
  return el("div", { class: failed ? "notice failed" : "notice", "data-key": run.status },
    sign("rest", failed ? "failed" : "paused"),
    el("h2", {}, failed ? "The research stopped because of a problem"
      : run.cut ? "This research was cut off" : "You stopped this research"),
    failed && el("p", { dir: "auto" }, run.error || "The server gave no reason."),
    run.cut && el("p", {}, "The server was shut down while the team was at work."),
    el("p", {}, "Everything found so far is kept. Continue picks up where it left off.",
      failed && reusable(run) && [" If the same problem comes back, ",
        el("a", { href: `#${run.id}/version-form` }, "make a new version"), " without the question that causes it."]),
    el("div", { class: "actions" }, el("button", { type: "button", class: "primary",
      onclick: ({ currentTarget }) => act(currentTarget, error, async () => {
        await post(`runs/${run.id}/resume`, { model: model.value });
        runs.setStatus(run.id, "running");
      }) }, icon("go"), "Continue"),
    el("span", { class: "quiet-text" }, "with"), model.parentNode),
    error);
}

/* ---------- Moving around ---------- */

function goTo(part) {
  if (!part) return scrollTo(0, 0);
  const place = $(part);
  if (!place) return;
  toggleRail(false);
  for (let box = place.closest("details"); box; box = box.parentElement.closest("details")) box.open = true;
  place.scrollIntoView();
  keepKin(() => place.focus({ preventScroll: true }));
  // A light on it, so that nobody has to look for the place after the jump.
  place.classList.remove("landed");
  void place.offsetWidth; // so that it shines again after a second jump
  place.classList.add("landed");
}

function toggleRail(open) {
  $("rail-toggle").ariaExpanded = String(open);
  if (open) $("rail").scrollIntoView(); // what it opens is as high as the window below this bar
}

/** Mark the part of the report that is in view in the list of contents. */
function follows() {
  if (!run?.report) return;
  const ids = parts(run).map(({ id }) => id);
  const here = ids.findLast((id) => $(id)?.getBoundingClientRect().top < innerHeight / 3) ?? ids[0];
  if (here === view.here) return;
  view.here = here;
  patch($("contents-list"), contents(run, here));
}

export function startRunPage() {
  // Where a paper will be, in case the log takes a while.
  $("sheet").append(el("div", { id: "blank", class: "panel", "aria-hidden": "true" }, Array.from({ length: 7 }, () => el("i"))));
  for (const name of Object.keys(PANELS)) {
    $("sheet").append(el("section", { id: name, class: "panel", tabindex: "-1", hidden: true }));
  }
  runs.watch(keepUp);
  $("rail-toggle").onclick = () => toggleRail($("rail-toggle").ariaExpanded !== "true");
  $("sheet").onclick = () => toggleRail(false);
  let waiting;
  addEventListener("scroll", () => {
    waiting ??= setTimeout(() => { waiting = null; follows(); }, 100);
  }, { passive: true });
  addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    if ($("rail-toggle").ariaExpanded === "true") {
      toggleRail(false);
      $("rail-toggle").focus();
    } else if (view.note) {
      view.toggleNote(null);
    }
  });
}
