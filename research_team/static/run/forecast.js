/** How long it takes: the time so far, what the last reports with this model took, and when this one is likely to
 *  be ready. There is no countdown and no percentage, because nobody knows more than those few reports tell. */

import { el } from "../dom.js";
import { RECORDED } from "../edition.js";
import { duration, range, time } from "../format.js";
import * as models from "../models.js";
import { worked } from "./state.js";

const ENOUGH = 3; // reports that make a range
const SHORT = 180; // seconds. For less, a bar would be over before you have understood it
const NUMBERS = { 3: "three", 4: "four", 5: "five" };

const pastOf = (run) => models.past(run.model.replace(": ", ":"), run.options.depth);

/** How long the last reports took, in a sentence. */
export function before(run, past = pastOf(run)) {
  if (!past.length) return "It is the first one with this model, so nobody knows how long it takes.";
  return past.length < ENOUGH ? `The last report took ${duration(past.at(-1))}.`
    : `Your last ${NUMBERS[past.length]} reports took ${range(Math.min(...past), Math.max(...past))}.`;
}

/** When a run is likely to be ready: { began, seconds, past, before, ready }, or nothing if it can't be compared. A new
 *  version uses earlier research again, and what is played back runs by another clock. */
export function forecast(run, now = Date.now()) {
  const seconds = worked(run, now);
  if (run.status !== "running" || seconds === null || run.branch || run.replayed || RECORDED) return null;
  const past = pastOf(run), began = now - seconds * 1000;
  const least = Math.min(...past), most = Math.max(...past), at = (s) => time(began + s * 1000);
  const ready = past.length < ENOUGH ? "" : seconds > most ? "This one takes longer than any of them."
    : seconds > least || at(least) === at(most) ? `Likely ready by ${at(most)}.` : `Likely ready between ${at(least)} and ${at(most)}.`;
  return { began: Math.round(began), seconds, past, before: before(run, past), ready };
}

/** The same in words, and with a `bar` that has a tick for each of those reports. */
export function outlook(run, bar = true) {
  const told = forecast(run);
  if (!told) return null;
  const { began, seconds, past, ready } = told, end = Math.max(...past) * 1.06;
  return [
    bar && past.length >= ENOUGH && end > SHORT && el("div", { class: "span", "aria-hidden": "true", "data-key": "span", "data-began": began, "data-end": end,
      vars: { "--now": Math.min(1, seconds / end) } }, past.map((s) => el("i", { vars: { "--at": s / end } }))),
    el("p", { class: "outlook", "data-key": "outlook" },
      el("span", {}, el("strong", {}, el("time", { "data-since": began, "data-short": true }, duration(seconds)), " so far."), ` ${told.before}`),
      ready && el("span", {}, ready)),
  ];
}

/** Move the bars on. The page calls this every few seconds (app.js). */
export function moveBars() {
  for (const bar of document.querySelectorAll("[data-began]")) {
    bar.style.setProperty("--now", Math.min(1, (Date.now() - bar.dataset.began) / 1000 / bar.dataset.end));
  }
}
