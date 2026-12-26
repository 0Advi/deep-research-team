/** Reaching someone who is looking at something else: the tab's title and icon, a line at the foot
 *  of the page, and the browser's own notifications if they are switched on. */

import { el, say } from "./dom.js";
import { shorten } from "./format.js";
import { stateOf } from "./runs.js";

const NEWS = {
  plan: "The plan is ready to check",
  evidence: "The evidence is ready for your choice",
  done: "The report is ready",
  failed: "The research stopped because of a problem",
};
const ICON = document.querySelector("link[rel=icon]");
const PLAIN = ICON.href;
const DOT = PLAIN.replace("</svg>", "<circle cx='24' cy='8' r='7' fill='%239ed6c1' stroke='%232f4a43' stroke-width='2'/></svg>");

const unseen = new Set(); // runs with news that nobody has looked at yet
const shown = new Set(); // open notifications, which hold private text
let screen = { id: null, title: "Research team" };

function draw() {
  document.title = (unseen.size ? `(${unseen.size}) ` : "") + screen.title;
  ICON.href = unseen.size ? DOT : PLAIN;
}

/** Tell on the app's icon how many things wait for you, if the page was installed as an app. */
export function badge(count) {
  (count ? navigator.setAppBadge?.(count) : navigator.clearAppBadge?.())?.catch(() => {}); // nobody has to be told that it can't
}

/** Whether someone can see how this run is doing: on its own page, or in the list on the first page. */
const inView = (id) => !document.hidden && (screen.id === null || screen.id === id);

function onPage(part) {
  const box = document.getElementById(part)?.getBoundingClientRect();
  return Boolean(box) && box.top < innerHeight && box.bottom > 0;
}

/** Say which run is on screen, or null for the first page, and what the tab should be called. */
export function onScreen(id, title) {
  screen = { id, title };
  for (const run of unseen) if (inView(run)) unseen.delete(run);
  draw();
}

/** A run has a new state. Its own page shows that already. */
export function announce(run) {
  const news = NEWS[stateOf(run)];
  if (news && (document.hidden || run.id !== screen.id)) tell(run, news, run.question);
}

/** Tell the reader something about a run, wherever they are. `part` is where on its page to look. */
export function tell(run, news, about, part) {
  const hash = [run.id, part].filter(Boolean).join("/");
  if (!document.hidden) say([`${news}: `, el("a", { href: `#${hash}` }, shorten(about, 90))], part && onPage(part));
  if (!inView(run.id)) unseen.add(run.id);
  draw();
  if (!isOn() || !document.hidden) return;
  const note = new Notification(news, { body: shorten(about, 200), tag: hash });
  shown.add(note);
  note.onclose = () => shown.delete(note);
  note.onclick = () => {
    window.focus();
    location.hash = hash;
    note.close();
  };
}

document.addEventListener("visibilitychange", () => onScreen(screen.id, screen.title));
window.addEventListener("pagehide", () => shown.forEach((note) => note.close()));

/* ---------- The browser's notifications ---------- */

/** "off", "on", "blocked" by the browser, or "missing" where pages can't show any. */
export function state() {
  if (!canNotify()) return "missing";
  if (Notification.permission === "denied") return "blocked";
  return isOn() ? "on" : "off";
}

// Phones have the interface but refuse to let a page use it, except through a service worker.
const canNotify = () => "Notification" in window && !/Android|iPhone|iPad/.test(navigator.userAgent);

const isOn = () => canNotify() && Notification.permission === "granted"
  && localStorage.getItem("notify") === "on";

export async function turn(on) {
  localStorage.setItem("notify", on ? "on" : "off");
  if (on) await Notification.requestPermission();
}
