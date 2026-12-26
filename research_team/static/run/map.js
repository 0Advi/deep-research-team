/** What holds a report up: its sources on one side, its statements on the other, and a line for every citation.
 *
 *  Take a source away, and what rests on it alone falls. So a reader sees in a moment how much depends on a page
 *  that they don't trust, and can have the report written again without it. */

import { $, act, el, svg } from "../dom.js";
import { number, plural } from "../format.js";
import { icon } from "../icons.js";
import * as runs from "../runs.js";
import { origin } from "./evidence.js";
import { blocks, statements, write } from "./markdown.js";
import { reusable } from "./version.js";

const FEWEST = 3; // statements. With fewer, the text itself tells enough
const MANY = 14; // of these, each gets one line
const WIDE = matchMedia("(min-width: 46em)"); // a phone has no room for the lines
const GAP = 10; // pixels between two sources

/** The statements of a report that cite a source, in the order of the text: [{ text, cited, part, short, doubt }].
 *  `short` are those of the short answer. */
export function claims(run) {
  const known = new Set(run.sources.map(({ n }) => n)), doubted = new Set(run.doubts.map(({ statement }) => statement));
  const found = [];
  let part = "", parts = 0;
  const take = (text) => {
    for (const { statement, numbers } of statements(text)) {
      const cited = [...new Set(numbers)].filter((n) => known.has(n));
      if (cited.length) found.push({ text: statement, cited, part, short: parts <= 1, doubt: doubted.has(statement) });
    }
  };
  const look = ({ tag, text, items, list, rows }) => {
    if (/^h/.test(tag)) {
      part = text;
      parts += 1;
      return;
    }
    if (text) take(text);
    for (const cell of (rows ?? []).flat()) take(cell);
    for (const item of items ?? list?.items ?? []) look(item);
  };
  blocks(run.report ?? "").forEach(look);
  return found;
}

/** The number under which a source counts, if several carry one text or are of one publisher. */
const roots = (run) => new Map(run.sources.map(({ n, same_as }) => [n, same_as ?? n]));

/** Those that go together with a source because they carry the same text: if it is wrong, so are they. */
export function copies(run, n) {
  const first = ({ n: own, same_as, why }) => (why === "text" ? same_as : own);
  const mine = first(run.sources.find((source) => source.n === n));
  return run.sources.filter((source) => first(source) === mine).map((source) => source.n);
}

/** How much a report leans on each source: number -> { times, alone }, where `alone` counts the statements that no
 *  other source supports. */
export function leaning(run, list) {
  const root = roots(run), found = new Map();
  for (const { cited } of list) {
    const alone = new Set(cited.map((n) => root.get(n))).size === 1;
    for (const n of cited) {
      const mine = found.get(n) ?? { times: 0, alone: 0 };
      found.set(n, { times: mine.times + 1, alone: mine.alone + (alone ? 1 : 0) });
    }
  }
  return found;
}

/** Whether a statement has nothing left to rest on without these sources. */
export const falls = ({ cited }, out) => cited.every((n) => out.has(n));

const listed = (numbers) => (numbers.length === 1 ? `source ${numbers[0]}`
  : `sources ${numbers.slice(0, -1).join(", ")} and ${numbers.at(-1)}`);

/** What the drawing says, in a sentence or two. */
export function verdict(run, list, out) {
  if (!out.size) {
    const [most] = [...leaning(run, list)].sort(([, a], [, b]) => b.alone - a.alone);
    const [n, { alone }] = most;
    return alone ? `It leans most on source ${n}: ${alone === list.length ? "every statement rests" : `${number(alone)} of ${plural(list.length, "statement")} ${alone === 1 ? "rests" : "rest"}`} on it alone.`
      : "Every statement has at least two sources that stand on their own.";
  }
  const without = `Without ${listed([...out].sort((a, b) => a - b))}`, fallen = list.filter((claim) => falls(claim, out));
  if (!fallen.length) return `${without}, every statement still has another source.`;
  if (fallen.length === list.length) return `${without}, nothing is left of this report.`;
  const short = list.filter((claim) => claim.short), gone = short.filter((claim) => falls(claim, out)).length;
  const answer = !short.length || !gone ? "The short answer still stands."
    : gone === short.length ? "Nothing is left of the short answer." : `${number(gone)} of them ${gone === 1 ? "is" : "are"} in the short answer.`;
  return `${without}, ${number(fallen.length)} of ${plural(list.length, "statement")} ${fallen.length === 1 ? "falls" : "fall"}. ${answer}`;
}

/** Whether there is enough to draw. */
export function holds(run) {
  const list = claims(run);
  return list.length >= FEWEST && leaning(run, list).size > 1;
}

export function map(run, view) {
  if (!holds(run)) return null;
  const list = claims(run), lean = leaning(run, list), used = run.sources.filter(({ n }) => lean.has(n));
  const out = run.without, error = el("p", { class: "error", role: "alert" });
  const toggle = (n) => {
    const all = copies(run, n), back = out.has(n);
    for (const one of all) if (back) out.delete(one); else out.add(one);
    view.draw();
  };
  const chip = (source) => {
    const { n } = source, { times, alone } = lean.get(n), gone = out.has(n);
    return el("button", { type: "button", class: "holds", "data-key": `s${n}`, "data-kin": `source-${n}`, "data-source": n, "aria-pressed": String(gone),
      "aria-label": `Take away source ${n}, ${origin(source)}. ${plural(times, "statement")} ${times === 1 ? "cites" : "cite"} it, ${alone ? number(alone) : "none"} rest on it alone`,
      onclick: () => toggle(n) },
    el("b", { class: "num" }, n), el("span", {}, origin(source)), el("i", { title: "Statements that cite it" }, number(times)));
  };
  let part = null;
  const rows = list.map((claim, i) => {
    const heading = claim.part !== part && el("li", { class: "of-part", "data-key": `p${i}`, dir: "auto" }, claim.part);
    part = claim.part;
    const down = falls(claim, out);
    return [heading, el("li", { class: ["claim", claim.short && "short", claim.doubt && "doubted", down && "fallen"].filter(Boolean).join(" "),
      "data-key": `c${i}`, "data-claim": i, "data-kin": `claim-${i}` },
    write(el("p", { dir: "auto" }), claim.text, () => ""),
    el("span", { class: "sr" }, down ? "Falls. " : "", `Rests on ${listed(claim.cited)}`),
    el("span", { class: "rests", "aria-hidden": "true" }, claim.cited.map((n) => el("b", { class: `num${out.has(n) ? " gone" : ""}` }, n))))];
  });
  const threads = list.flatMap((claim, i) => claim.cited.map((n) => svg("path", { "data-key": `t${n}-${i}`, "data-from": n, "data-to": i,
    "data-kin": `source-${n} claim-${i}`, class: [out.has(n) && "gone", claim.doubt && "doubted"].filter(Boolean).join(" ") || null })));
  const urls = run.sources.filter(({ n }) => out.has(n)).map(({ url }) => [url, "drop"]);
  return [
    el("h2", {}, "What holds it up"),
    el("p", {}, "Every line is a citation. Take a source away to see which statements fall without it."),
    el("p", { class: "verdict", role: "status", "data-key": "verdict" }, verdict(run, list, out)),
    el("div", { class: `board${list.length > MANY ? " many" : ""}`, id: "board", "data-key": "board" },
      svg("svg", { class: "threads", "aria-hidden": "true", "data-key": "threads" }, threads),
      el("div", { class: "holders", role: "group", "aria-label": "Sources", "data-key": "holders" }, used.map(chip)),
      el("ol", { class: "claims", "data-key": "claims" }, rows)),
    out.size > 0 && el("div", { class: "actions", "data-key": "what-now" },
      reusable(run) && el("button", { type: "button", class: "primary", onclick: ({ currentTarget }) => act(currentTarget, error, () =>
        runs.start({ plan: null, choices: Object.fromEntries(urls) }, `runs/${run.id}/branch`)) }, icon("version"), `Write it again without ${out.size === 1 ? "it" : "them"}`),
      el("button", { type: "button", class: "quiet", onclick: () => { out.clear(); view.draw(); } }, icon("undo"), out.size === 1 ? "Put it back" : "Put them back")),
    error,
  ];
}

/** Where to put things of these heights that would each like to be at a certain place, so that none covers another:
 *  the upper edge of each. */
export function spread(wishes, heights, room, gap = GAP) {
  const order = wishes.map((wish, i) => i).sort((a, b) => wishes[a] - wishes[b]), tops = [];
  let free = 0;
  for (const i of order) {
    tops[i] = Math.max(free, wishes[i] - heights[i] / 2);
    free = tops[i] + heights[i] + gap;
  }
  // What hangs over the end goes up again, and pushes the others.
  let last = Math.max(room, heights.reduce((sum, height) => sum + height + gap, -gap));
  for (const i of [...order].reverse()) {
    tops[i] = Math.min(tops[i], last - heights[i]);
    last = tops[i] - gap;
  }
  return tops;
}

/** Put each source beside its statements and draw the lines. What fits is only known once the page is laid out, so
 *  this is called after every drawing, and when the window changes. */
export function hang() {
  const board = $("board");
  if (!board?.offsetParent) return;
  const chips = [...board.querySelectorAll("[data-source]")], paths = [...board.querySelectorAll(".threads path")];
  if (!WIDE.matches) {
    for (const chip of chips) chip.style.removeProperty("--y");
    return;
  }
  const frame = board.getBoundingClientRect(), rows = [...board.querySelectorAll("[data-claim]")];
  const place = new Map(rows.map((row) => {
    const box = row.getBoundingClientRect();
    return [row.dataset.claim, { x: box.left - frame.left, y: box.top - frame.top + box.height / 2 }];
  }));
  const mine = (chip) => paths.filter((path) => path.dataset.from === chip.dataset.source);
  const wishes = chips.map((chip) => {
    const ys = mine(chip).map((path) => place.get(path.dataset.to).y);
    return ys.reduce((sum, y) => sum + y, 0) / ys.length;
  });
  const heights = chips.map((chip) => chip.offsetHeight), tops = spread(wishes, heights, board.offsetHeight);
  chips.forEach((chip, i) => {
    chip.style.setProperty("--y", `${tops[i]}px`);
    const x = chip.offsetLeft + chip.offsetWidth, lines = mine(chip), room = heights[i] - 14;
    lines.forEach((path, k) => {
      const to = place.get(path.dataset.to), y = tops[i] + 7 + (room * (k + 1)) / (lines.length + 1), half = (to.x - x) / 2;
      path.setAttribute("d", `M${x} ${y.toFixed(1)}C${x + half} ${y.toFixed(1)} ${to.x - half} ${to.y.toFixed(1)} ${to.x} ${to.y.toFixed(1)}`);
    });
  });
}
