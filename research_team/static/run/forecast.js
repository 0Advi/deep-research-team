/** How long it takes: the time so far, what the last reports with this model took, and when this one is likely to
 *  be ready. There is no countdown and no percentage, because nobody knows more than those few reports tell. */

import { el } from "../dom.js";
import { duration, range, time } from "../format.js";
import * as models from "../models.js";
import { worked } from "./state.js";

const ENOUGH = 3; // reports that make a range
const SHORT = 180; // seconds. For less, a bar would be over before you have understood it
const NUMBERS = { 3: "three", 4: "four", 5: "five" };

/** What to say: { began, past, words: [[text or a time of day]] }, or nothing if this run can't be compared. */
export function forecast(run, now = Date.now()) {
  const seconds = worked(run, now);
  if (run.status !== "running" || seconds === null || run.branch) return null; // a new version uses earlier research again
  const past = models.past(run.model.replace(": ", ":"), run.options.depth), began = now - seconds * 1000;
  const least = Math.min(...past), most = Math.max(...past), at = (s) => time(began + s * 1000);
  const before = !past.length ? "It is the first one with this model, so nobody knows how long it takes."
    : past.length < ENOUGH ? `The last one took ${duration(past.at(-1))}.` : `Your last ${NUMBERS[past.length]} took ${range(least, most)}.`;
  const ready = past.length < ENOUGH ? "" : seconds > most ? "This one takes longer than any of them."
    : seconds > least || at(least) === at(most) ? `Likely ready by ${at(most)}.` : `Likely ready between ${at(least)} and ${at(most)}.`;
  return { began: Math.round(began), seconds, past, before, ready };
}

/** The same in words, and with a bar that has a tick for each of those reports. */
export function outlook(run) {
  const told = forecast(run);
  if (!told) return null;
  const { began, seconds, past, before, ready } = told, end = Math.max(...past) * 1.06;
  return [
    past.length >= ENOUGH && end > SHORT && el("div", { class: "span", "aria-hidden": "true", "data-key": "span", "data-began": began, "data-end": end,
      vars: { "--now": Math.min(1, seconds / end) } }, past.map((s) => el("i", { vars: { "--at": s / end } }))),
    el("p", { class: "outlook", "data-key": "outlook" },
      el("span", {}, el("strong", {}, el("time", { "data-since": began, "data-short": true }, duration(seconds)), " so far."), ` ${before}`),
      ready && el("span", {}, ready)),
  ];
}

/** Move the bars on. The page calls this every few seconds (app.js). */
export function moveBars() {
  for (const bar of document.querySelectorAll("[data-began]")) {
    bar.style.setProperty("--now", Math.min(1, (Date.now() - bar.dataset.began) / 1000 / bar.dataset.end));
  }
}
