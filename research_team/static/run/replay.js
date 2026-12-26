/** Plays back how a report was made, from its log, as if it happened now, only faster.
 *
 *  A `Replay` looks like the stream of a run at work (view.js), so the page shows it with everything that moves
 *  there. The log leaves out what comes many times a second: the draft word by word, the sentences that are weighed
 *  and the statements as they are checked. `filled` puts them back, from what the log knows about how it ended. */

import { el } from "../dom.js";
import { icon } from "../icons.js";
import { blocks, statements } from "./markdown.js";

const LASTS = 24; // seconds that a replay takes, if nobody changes its speed
const SHORTEST = 2; // seconds of work that are worth to be played back
const LONGEST = 45; // seconds of a wait that are played. Whoever went to sleep over a plan need not do so again
const SPEEDS = [1, 5, 10, 20, 50];
const WORDS = 4; // of the draft at a time

/** The events of a log with their times in seconds from its beginning, without long waits: [{ t, event }]. */
export function timed(log) {
  let t = 0, last = null;
  return log.map((event) => {
    const at = event.at ?? last;
    if (last !== null && at !== null) t += Math.min(Math.max(0, at - last), LONGEST);
    last = at;
    return { t, event };
  });
}

/** Whether there is something to see: the logs of the first versions have no times. */
export const playable = (log) => timed(log).at(-1)?.t > SHORTEST;

/** The text of a report before single statements were put right, as far as the log tells. */
export const drafted = ({ report, corrected }) => (corrected ?? []).reduce((text, { before, after }) =>
  text.replace(open(after), () => open(before)), report);
const open = (sentence) => sentence.replace(/[.!?]$/, ""); // its citation stands before the full stop

/** Events at even distances between two times. */
const between = (from, to, events) => events.map((event, i) => ({ t: from + ((to - from) * (i + 1)) / (events.length + 1), event }));

/** A log as it was live, with what it leaves out put back. */
export function filled(log) {
  if (log.some(({ type }) => type === "draft" || type === "checked")) return timed(log); // it was recorded with everything
  const all = timed(log), found = [...all], last = all.findLast(({ event }) => event.type === "report")?.event;
  all.forEach(({ t, event }, i) => {
    const next = (...types) => all.slice(i + 1).find((other) => types.includes(other.event.type));
    if (event.type === "progress" && event.stage === "weighing") {
      const back = next("findings", "progress", "status");
      const seen = all.slice(i + 1).find((other) => other.event.type === "findings" && other.event.id === event.id)?.event.findings ?? [];
      if (back) found.push(...between(t, back.t, seen.map(({ quote, url, title }) => ({ type: "judged", id: event.id, sure: 0.9, quote, url, title }))));
    }
    if (event.type === "draft_start" && last) {
      const end = next("fact_check", "report", "rewrite", "status"), text = drafted(last).match(new RegExp(`(?:\\S+\\s*){1,${WORDS}}`, "g")) ?? [];
      if (end) found.push(...between(t, end.t, text.map((part) => ({ type: "draft", text: part }))));
    }
    if (event.type === "fact_check" && last) {
      const end = next("repair", "report", "rewrite", "status"), list = blocks(drafted(last)).flatMap(({ text, items, rows }) =>
        [text, ...(items ?? []).map((item) => item.text), ...(rows ?? []).flat()].filter(Boolean).flatMap(statements)).map(({ statement }) => statement);
      const bad = new Set([...(last.doubts ?? []).map(({ statement }) => statement), ...(last.corrected ?? []).map(({ before }) => before)]);
      if (end) found.push(...between(t, end.t, list.slice(0, event.count).map((statement, n) => ({ type: "checked", n, statement, passed: !bad.has(statement) }))));
    }
  });
  return found.sort((a, b) => a.t - b.t);
}

export class Replay {
  /** `events` as from `filled`. Whenever it goes back in time it calls `rewind`, and then tells everything anew up to
   *  that moment. */
  constructor(events, { speed, rewind = () => {}, changed = () => {} } = {}) {
    Object.assign(this, { events, rewind, changed, onopen: null, onmessage: null, onerror: null });
    this.length = events.at(-1)?.t ?? 0;
    this.speed = speed ?? SPEEDS.find((one) => this.length / one <= LASTS) ?? SPEEDS.at(-1);
    this.place = 0; // seconds
    this.next = 0; // number of the event that comes next
    this.ends = [];
    this.playing = false;
    setTimeout(() => {
      if (this.closed) return;
      this.onopen?.();
      this.play();
    }, 0);
  }
  addEventListener(name, heard) {
    if (name === "end") this.ends.push(heard);
  }
  close() {
    this.pause();
    this.closed = true;
  }
  play() {
    if (this.playing || this.closed) return;
    this.playing = true;
    this.last = performance.now();
    this.timer = setInterval(() => this.tick(), 40);
    this.changed();
  }
  pause() {
    this.playing = false;
    clearInterval(this.timer);
    if (!this.closed) this.changed();
  }
  tick(now = performance.now()) {
    this.place = Math.min(this.length, this.place + ((now - this.last) / 1000) * this.speed);
    this.last = now;
    this.tell();
    this.changed();
    if (this.next === this.events.length) this.finish();
  }
  /** Go to a moment. */
  seek(place) {
    if (place < this.place) {
      this.next = 0;
      this.rewind();
    }
    this.place = Math.min(this.length, Math.max(0, place));
    this.tell();
    this.changed();
  }
  finish() {
    if (this.closed) return;
    this.close();
    for (const heard of this.ends) heard();
  }
  tell() {
    const now = Date.now() / 1000;
    while (!this.closed && this.next < this.events.length && this.events[this.next].t <= this.place) {
      const { event } = this.events[this.next];
      this.next += 1;
      // The page counts the time since an event, so it has to be one of today.
      this.onmessage?.({ data: JSON.stringify({ ...event, at: now }), lastEventId: String(this.next) });
    }
  }
}

const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;

/** What controls a replay, at the foot of the window. */
export function controls(replay, leave) {
  const { place, length, speed, playing } = replay;
  return [
    el("button", { type: "button", class: "quiet", "data-key": "play", "aria-label": playing ? "Pause" : "Go on", onclick: () => (playing ? replay.pause() : replay.play()) }, icon(playing ? "pause" : "go")),
    el("input", { type: "range", min: "0", max: length.toFixed(1), step: "0.1", value: place.toFixed(1), "aria-label": "Moment of the research", "aria-valuetext": `${clock(place)} of ${clock(length)}`,
      "data-key": "place", vars: { "--done": length ? (place / length).toFixed(4) : 0 }, oninput: ({ target }) => replay.seek(Number(target.value)) }),
    el("span", { class: "moment", "data-key": "moment" }, `${clock(place)} of ${clock(length)}`),
    el("label", { "data-key": "speed" }, el("span", { class: "sr" }, "Speed"), el("span", { class: "select" }, el("select", { onchange: ({ target }) => { replay.speed = Number(target.value); replay.changed(); } },
      SPEEDS.map((one) => el("option", { value: one, selected: one === speed }, `${one}×`))))),
    el("button", { type: "button", class: "quiet", "data-key": "leave", onclick: leave }, icon("report"), "To the report"),
  ];
}
