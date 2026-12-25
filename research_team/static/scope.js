/** How thorough the team is and where it may look: choosing it with a question, and telling it at a run. */

import { $, el, patch, setText } from "./dom.js";

export const DEPTHS = {
  quick: ["Quick", "One researcher looks, and nobody reviews the evidence. For a first answer."],
  normal: ["Normal", "Several researchers, and a reviewer who throws out weak evidence."],
  thorough: ["Thorough", "More researchers, and another round for what is still missing."],
};
const PLACES = { web: "the web", papers: "journal articles", documents: "your documents" };
const NEVER = "never look at"; // the sites that nobody wants to see again are remembered in this browser

const sites = (field) => field.value.split(/[\s,;]+/).filter(Boolean);

/** Set up the choices on the first page. `changed` is called after each. */
export function startScope(changed) {
  patch($("depth"), Object.entries(DEPTHS).map(([value, [name]]) => el("label", { class: "chip" },
    el("input", { type: "radio", name: "depth", value, checked: value === "normal", onchange: changed }), name)));
  $("never").value = localStorage.getItem(NEVER) ?? "";
  $("never").onchange = () => localStorage.setItem(NEVER, $("never").value.trim());
  $("sites").open = Boolean($("never").value);
}

export const depth = () => document.querySelector("[name=depth]:checked").value;

/** What was chosen, as the server takes it. */
export const scope = () => ({
  depth: depth(),
  look: {
    ...Object.fromEntries(Object.keys(PLACES).map((place) => [place, $(`look-${place}`).checked])),
    only: sites($("only")), never: sites($("never")),
  },
});

export const drawDepth = () => setText($("depth-note"), DEPTHS[depth()][1]);

/** What was chosen for a run, in sentences, or nothing if it is a normal one that looks everywhere. */
export function inWords({ depth: chosen, look = {} }) {
  const open = Object.keys(PLACES).filter((place) => look[place] !== false).map((place) => PLACES[place]);
  return [
    chosen === "quick" && "A quick look. ",
    chosen === "thorough" && "Researched thoroughly. ",
    open.length < 3 && `Looked only in ${open.join(" and ")}. `,
    look.only?.length > 0 && `Of the web, only ${look.only.join(", ")}. `,
    look.never?.length > 0 && `Without ${look.never.join(", ")}. `,
  ].filter(Boolean);
}
