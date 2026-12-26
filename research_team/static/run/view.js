/** The page of one run: its stream of events, and the panels that draw it. */

import { post, stream } from "../api.js";
import { $, act, el, patch, say, setText } from "../dom.js";
import { RECORDED } from "../edition.js";
import { duration, number, when } from "../format.js";
import { icon, sign } from "../icons.js";
import { keepKin, markKin } from "../kin.js";
import { remember } from "../live.js";
import { cross } from "../motion.js";
import { onScreen } from "../notify.js";
import * as models from "../models.js";
import * as runs from "../runs.js";
import { inWords } from "../scope.js";
import { sought, tint } from "../tint.js";
import { markRead } from "../unread.js";
import { actions, offers } from "./actions.js";
import { again } from "./again.js";
import { startAsking } from "./ask.js";
import { choose } from "./choose.js";
import { follow } from "./follow.js";
import { hang, map } from "./map.js";
import { plan } from "./plan.js";
import { canRead, drawReader, learn } from "./reader.js";
import { Replay, controls, filled, playable } from "./replay.js";
import { headings, report, sameNote } from "./report.js";
import { headline, stages } from "./stages.js";
import { blank, reducers, waitsFor, worked } from "./state.js";
import { contents, parts, pieces, thread } from "./thread.js";
import { silence } from "./listen.js";
import { learnSteps, trace } from "./trace.js";
import { reusable, version } from "./version.js";
import { work } from "./work.js";

/** What the sheet of a run shows below its title, from top to bottom.
 *
 *  To add a panel, write a function that takes the run and returns nodes, or null to show nothing,
 *  and add it here. It is called after every event. Only the differences reach the page, so whatever
 *  the reader has open, typed or selected stays. A node that a panel keeps between calls and looks
 *  after itself, such as a form, needs a `data-key` that no other node ever has. */
const PANELS = { notice, plan, choose, report, map, follow, version, again, work, trace };

const RESTING = new Set(["done", "failed", "stopped"]);
const QUIET = 400; // ms without a message, after which the past has been told and news begins
const SLOWLY = 250; // ms between two drawings of what comes in many times a second
const PATIENCE = 150; // ms that opening a run waits for its log, so that the page can turn straight to it

// Run id -> what this tab knows about it. Coming back to a run fills the same object again, because its
// forms, and an answer that is still on its way, hold on to it.
const opened = new Map();
let run = null; // what the events say so far
let source, live, settling, retry; // the stream
let replay = null; // instead of it, while the making of a report is played back
let hold = 0; // draw nothing until this many events are back, after connecting again
let target = ""; // the part of the page to go to once it is there
let opening = () => {}; // to call once there is something to see
let told = false; // the past is on the page, so whatever comes in now is news
let scene = ""; // what the page is about at the moment
let crossing = false; // the page is about to cross over to the next scene, and then draws whatever has come in

/* ---------- The stream ---------- */

/** The run on the page and its view, for whoever acts on them from outside. */
export const onPage = () => ({ run, view });
export const offersHere = () => (run ? offers(run, view) : []);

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
  endReplay();
  silence();
  if (run.status === "running") remember(run); // for its entry in the list
  run = null;
  hold = 0;
  told = false;
  scene = "";
  $("run").classList.remove("fresh");
  view.note = null;
  view.wide = false;
  drawReader(null, view);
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

function connect(listed, from = stream(listed.id)) {
  const mine = run;
  const settle = () => {
    clearTimeout(settling);
    // A run that rests has only a past.
    if (!live && !RESTING.has(listed.status)) settling = setTimeout(caughtUp, QUIET);
  };
  live = false;
  source = from;
  source.onopen = () => {
    live = Boolean(replay); // what was missed while the connection was gone comes first
    if (mine.offline) setText($("run-error"), ""); // which most likely said that the server is gone
    mine.offline = false;
    settle();
    draw();
  };
  source.onmessage = ({ data, lastEventId }) => {
    const event = JSON.parse(data);
    // These come many times a second. The log doesn't keep them, and only one panel shows them.
    const panel = { draft: "report", checked: "report", judged: "work" }[event.type];
    if (panel) {
      const first = event.type === "draft" && !mine.text && !mine.before; // with it, the page is about something else
      reducers[event.type](mine, event);
      return draw(first ? "all" : panel, event.type === "judged" ? SLOWLY : undefined);
    }
    mine.events = Number(lastEventId);
    if (!replay) mine.log.push(event);
    reducers[event.type]?.(mine, event, event.at && event.at * 1000);
    if (live && event.type === "status") tellList(mine);
    settle();
    draw();
  };
  source.addEventListener("end", async () => {
    source.close();
    if (replay) endReplay();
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

/** The list of all runs learns from this page how the run is doing. What is played back is no news. */
const tellList = (mine) => !replay && runs.setStatus(mine.id, mine.status, waitsFor(mine) || null);

/* ---------- Playing back how a report was made ---------- */

function watch() {
  const listed = { ...runs.find(run.id), status: "running" }, { log, answers, kept } = run;
  const begin = () => Object.assign(run, blank(listed), { replayed: true });
  disconnect();
  view.note = null;
  view.wide = false;
  replay = new Replay(filled(log), { rewind: begin, changed: steer });
  replay.after = { log, answers, kept }; // what the page knew, to have it again when it is over
  view.replays = true;
  begin();
  connect(listed, replay); // everything that comes from there is seen to arrive
  $("sheet").inert = true; // there is nothing to press in the past
  $("run").classList.add("replays");
  $("replay").hidden = false;
  scrollTo(0, 0);
  view.draw();
  steer();
  $("replay").querySelector("button").focus({ preventScroll: true });
}

/** Draw the controls. The browser no longer takes the place of the slider from its attribute once somebody has moved it. */
function steer() {
  if (!replay || $("replay").hidden) return;
  patch($("replay"), controls(replay, () => { replay.seek(Infinity); replay.finish(); }));
  $("replay").querySelector("input").value = replay.place;
}

function endReplay() {
  if (!replay) return;
  const { after } = replay;
  replay.close();
  replay = null;
  view.replays = false;
  Object.assign(run, after, { replayed: false });
  $("sheet").inert = false;
  $("run").classList.remove("replays");
  $("replay").hidden = true;
  focusTitle();
}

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
  note: null, // the open citation: { scope, row, at, n, statement, clause, why }
  walk: "", // what the arrows of the note go through: "doubts", or every citation of the text
  wide: false, // the note has become the page that the quote is from (reader.js)
  here: "", // the part of the report in view
  draw: () => { draw(); flush(); },
  /** Open the note of a citation. The same again, or null, closes it. With `keys`, somebody uses the keyboard, so
   *  the focus goes into the note, and back when it closes. */
  toggleNote(note, { walk = "", keys = false } = {}) {
    const cite = pressed();
    view.note = sameNote(note, view.note) ? null : note;
    view.walk = walk;
    view.wide &&= view.note !== null;
    view.draw();
    if (!view.note) cite?.focus({ preventScroll: true });
    else if (keys) $("note")?.focus({ preventScroll: true });
    reveal(Boolean(walk));
  },
  canRead: (n) => canRead(run, n),
  /** Read the page that the open note is from. */
  readOn() {
    view.wide = true;
    view.draw();
    $("reader").focus({ preventScroll: true });
    reveal(true);
  },
  /** Go on to the next citation, or back to the one before. */
  step(by) {
    const list = citations(), next = list[list.indexOf(pressed()) + by], onCite = document.activeElement === pressed();
    if (!next) return;
    next.onclick(undefined, view.walk);
    if (onCite) pressed()?.focus({ preventScroll: true });
    reveal(true);
  },
  /** Go through the statements to double-check, one after the other. */
  goThrough: ({ detail } = {}) => document.querySelector("#report .doubt .cite")?.onclick({ detail }, "doubts"),
  watch,
  replays: false, // whether that is going on
};

/** The citation whose note is open. */
const pressed = () => document.querySelector(".cite[aria-expanded=true]");

/** Those that the arrows of the note go through. */
function citations() {
  const text = pressed()?.closest(".prose");
  if (!text) return [];
  return view.walk ? [...text.querySelectorAll(".doubt")].map((doubt) => doubt.querySelector(".cite")).filter(Boolean)
    : [...text.querySelectorAll(".cite")];
}

const lies = (card, how) => getComputedStyle(card).position === how; // "absolute" beside the text, "fixed" as a sheet at the foot

/** Tell in the open note how far along the citations it is, and keep it in the window as a whole. */
function fit() {
  const card = $("note"), list = $("note-where") ? citations() : [], at = list.indexOf(pressed());
  if (at < 0) return;
  setText($("note-where"), `${view.walk ? "Doubt " : ""}${at + 1} of ${list.length}`);
  (card ?? $("reader")).ariaLabel = `Citation ${at + 1} of ${list.length}, quotes from source ${view.note.n}`;
  $("note-back").ariaDisabled = at === 0 ? "true" : null;
  $("note-next").ariaDisabled = at === list.length - 1 ? "true" : null;
  if (!card || !lies(card, "absolute")) return;
  card.style.removeProperty("--lift");
  const { top, bottom } = card.getBoundingClientRect(), room = 16;
  const lift = bottom > innerHeight - room ? Math.min(bottom - innerHeight + room, top - room) : Math.min(top - room, 0);
  if (lift) card.style.setProperty("--lift", `${lift}px`);
}

/** Scroll to where a citation and its note can be seen together. Beside the text a note always finds its place, so
 *  there it is only needed for a citation that was not on the screen, which is when you `moved` on. */
function reveal(moved) {
  const card = $("note"), cite = pressed(), sheet = Boolean(card) && lies(card, "fixed");
  if (!cite || !(moved || sheet)) return;
  const head = lies($("rail"), "sticky") && $("rail").offsetWidth > innerWidth / 2 ? $("rail").offsetHeight : 0;
  const foot = innerHeight - (sheet ? card.offsetHeight : 0), room = foot - head;
  const { top, bottom } = cite.getBoundingClientRect(), near = Math.min(110, room / 4);
  if (top >= head + near && bottom <= foot - near) return;
  scrollBy(0, top - head - room * 0.4);
  fit();
}

let timer;
const stale = new Set(); // names of panels to draw, or "all"

/** Draw soon: everything, or only one panel. */
function draw(panel = "all", wait = 60) {
  stale.add(panel);
  timer ??= setTimeout(flush, wait);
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
 *  there it matters whether anything is known yet and how many of the researchers have come back. */
function subject() {
  if (run.report !== null) return "report";
  if (RESTING.has(run.status)) return run.status;
  const lanes = Object.values(run.lanes);
  return waitsFor(run) || (run.text || run.before ? "draft"
    : `work-${lanes.filter((lane) => lane.findings).length}-${lanes.some((lane) => lane.findings || lane.hints.length)}`);
}

function paint() {
  crossing = false;
  if (!run) return;
  const focused = document.activeElement, everything = stale.has("all");
  const names = everything ? Object.keys(PANELS) : [...stale];
  if (everything) header();
  stale.clear();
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
  drawReader(run, view);
  hang();
  fit();
  follows();
  markKin();
  // What had the focus may be gone, such as the button that started the next step. A note that went on to another
  // citation has the same buttons there.
  if (!focused.isConnected) (focused.id && $(focused.id) ? $(focused.id) : $("title")).focus({ preventScroll: true });
  if (run.events) opening();
  if (replay) return;
  if (run.report !== null && live && !document.hidden) markRead(run.id);
  if (run.status === "done" && run.report !== null && run.learned !== run.answers.length) { // an answer may bring more
    run.learned = run.answers.length;
    learn(run).then(() => run && view.note && draw());
  }
  if (RESTING.has(run.status) && run.stepsOf !== run.events) { // there are more after every stretch of work
    run.stepsOf = run.events;
    learnSteps(run).then(() => run && draw());
  }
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
  const names = [...run.earlier, run.model].map((name) => models.short(name.replace(": ", ":")));
  const how = names.length === 1 && names[0] === "demo mode" ? "in demo mode" : `with ${names.join(", then ")}`;
  const date = when(run.created);
  const asked = `Asked ${/day at /.test(date) ? date[0].toLowerCase() + date.slice(1) : `on ${date}`}, ${how}. `;
  const earlier = run.from ?? run.again ?? run.options.follows;
  const relation = earlier && [run.from ? "A new version of " : run.again ? "Looks again at " : "Follows up on ",
    runs.find(earlier) ? el("a", { href: `#${earlier}` }, "earlier research") : "earlier research", ". "];
  const facts = run.status === "done" && [
    run.seconds > 0 && `${duration(run.seconds)} of work`,
    run.tokens > 0 && `${number(run.tokens)} tokens`,
  ].filter(Boolean);
  return [asked, inWords(run.options), relation, facts?.length > 0 && `${facts.join(", ")}. `,
    run.status === "done" && !replay && playable(run.log) && el("button", { type: "button", class: "bare link", onclick: watch }, "Watch how it was made")];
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
  $("rail-ask").hidden = run.status !== "done" || !run.sources.length || RECORDED;
  $("rail-ask").href = `#${run.id}/follow-up`;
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
  const model = models.picker(`resume-${run.id}`, run.model.replace(": ", ":"), "Model to continue with");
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

/** Go to a part of the page by its id, or by "h2" for the heading with this number. */
function goTo(part) {
  if (!part) return scrollTo(0, 0);
  const [, n] = part.match(/^h(-?\d+)$/) ?? [], place = $(n ? headings(run)[n]?.id ?? "report" : part);
  if (!place) return;
  if (view.note && !place.closest(".prose")) view.toggleNote(null); // it belongs to the text, and would lie over the rest
  toggleRail(false);
  for (let box = place.closest("details"); box; box = box.parentElement.closest("details")) box.open = true;
  place.scrollIntoView();
  keepKin(() => place.focus({ preventScroll: true }));
  // A light on it, so that nobody has to look for the place after the jump.
  place.classList.remove("landed");
  void place.offsetWidth; // so that it shines again after a second jump
  place.classList.add("landed");
  // Somebody looked for words, so those are the place.
  const first = tint(section(place), sought()), box = first?.getBoundingClientRect();
  if (box && (box.bottom > innerHeight - 60 || box.top < 90)) scrollBy(0, box.top - innerHeight / 3);
}

/** A place with what belongs to it: a heading has the text up to the next one. */
function section(place) {
  const row = place.closest(".row"), nodes = [row ?? place];
  if (row && /^H[23]$/.test(place.nodeName)) {
    for (let next = row.nextElementSibling; next && !next.querySelector(":scope > :is(h2, h3)"); next = next.nextElementSibling) nodes.push(next);
  }
  return nodes;
}

function toggleRail(open) {
  $("rail-toggle").ariaExpanded = String(open);
  if (open) $("rail").scrollIntoView(); // what it opens is as high as the window below this bar
}

/** Mark the part of the report that is in view in the list of contents, and tell how far it is read. */
function follows() {
  if (!run?.report) return;
  const { top, height } = document.querySelector("#report .prose").getBoundingClientRect();
  $("progress").style.setProperty("--read", Math.min(1, Math.max(0, (innerHeight / 3 - top) / (height - innerHeight / 3))).toFixed(3));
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
  if (!RECORDED) startAsking(() => run, view);
  for (const width of ["(max-width: 29.99em)", "(min-width: 40em)"]) matchMedia(width).addEventListener("change", () => run && draw());
  models.watch(() => run && draw()); // how long the last reports took is known only now
  $("rail-toggle").onclick = () => toggleRail($("rail-toggle").ariaExpanded !== "true");
  $("sheet").onclick = () => toggleRail(false);
  let waiting;
  addEventListener("scroll", () => {
    waiting ??= setTimeout(() => { waiting = null; follows(); }, 100);
  }, { passive: true });
  addEventListener("resize", () => run && (hang(), fit()), { passive: true });
  new ResizeObserver(() => run && hang()).observe($("map")); // also once its fonts are there
  addEventListener("keydown", (event) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[event.key], { altKey, ctrlKey, metaKey } = event;
    if (by && view.note && !altKey && !ctrlKey && !metaKey && event.target.closest?.("#note, #reader, .cite")) {
      event.preventDefault();
      return view.step(by);
    }
    if (event.key !== "Escape" || event.defaultPrevented) return;
    if ($("rail-toggle").ariaExpanded === "true") {
      toggleRail(false);
      $("rail-toggle").focus();
    } else if (view.note) {
      view.toggleNote(null);
    }
  });
}
