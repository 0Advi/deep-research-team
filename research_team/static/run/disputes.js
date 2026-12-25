/** Sources that contradict each other, and what the judge made of it. */

import { el } from "../dom.js";
import { origin, quote, sourceLink } from "./evidence.js";

/** The judge's ruling in words, or `missing`. A side is called by its number, once it has one. */
export function ruling({ verdict, sides }, missing = "Not judged") {
  const [one, two] = sides.map((side) => (side.n ? `Source ${side.n}` : origin(side)));
  return {
    first: `${one} is better supported`,
    second: `${two} is better supported`,
    both: "Both can be right",
    unclear: "The evidence does not settle it",
  }[verdict] ?? missing;
}

/** Each case with both sides, and the ruling in the margin. `sources` give the sides their numbers. */
export const disputes = (items, sources) => items.map((item) => {
  const sides = item.sides.map((side) => ({ ...side, n: sources.find((source) => source.url === side.url)?.n }));
  return el("section", { class: "row dispute", "data-key": `dispute-${item.id}` },
    el("div", {},
      el("h3", { dir: "auto" }, item.about),
      el("div", { class: "sides" }, sides.map((side) => el("div", {},
        el("p", { class: "source" }, side.n && [el("b", {}, side.n), " "], sourceLink(side)),
        side.claim !== side.quote && el("p", { dir: "auto" }, side.claim),
        quote(side.quote))))),
    el("div", { class: "side" },
      el("p", { class: "ruling" }, `${ruling({ ...item, sides })}.`),
      item.reason && el("p", { dir: "auto" }, item.reason)));
});
