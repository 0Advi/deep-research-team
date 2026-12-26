/** What can be done from the field that finds everything (palette.js).
 *
 *  To add something, add an entry to one of the lists: a `label`, the name of an `icon`, a `note` if one is needed,
 *  and what to `run`. What can be done with a run is in run/actions.js. */

import { $, say } from "./dom.js";
import * as models from "./models.js";
import { ask } from "./run/ask.js";
import { offersHere, onPage } from "./run/view.js";
import * as runs from "./runs.js";
import { scope } from "./scope.js";

const go = (hash) => () => { location.hash = hash; };
const theme = (value, label, icon) => ({ label, icon, run: () => document.querySelector(`[name=theme][value="${value}"]`).click(),
  when: () => (localStorage.getItem("theme") ?? "") !== value });

const ALWAYS = [
  { label: "Ask a new question", icon: "ask", run: () => { if (location.hash) location.hash = ""; else $("question").focus(); } },
  { label: "Your research", icon: "report", run: go("research") },
  { label: "Models", icon: "model", run: go("models") },
  { label: "Settings", icon: "set", run: () => $("settings").showPopover() },
  theme("dark", "Dark theme", "moon"), theme("light", "Light theme", "sun"), theme("", "Theme of this device", "screen"),
  { label: "Sign out", icon: "leave", run: () => $("sign-out").click() },
];

const short = (text) => (text.length > 80 ? `${text.slice(0, 80).trimEnd()}…` : text);

/** What the words in the field could be asked as: the report on the page, or new research. */
function asking(question) {
  if (question.length < 3) return [];
  const { run, view } = onPage(), team = $("model").value, name = models.short(team);
  const begin = (depth) => () => runs.start({ ...scope(), question, depth, model: team, auto_approve: depth === "quick" || $("auto").checked })
    .catch((problem) => say(problem.message));
  const takes = (depth) => { const pace = models.pace(team, depth); return `${pace ? `About ${pace} ` : ""}with ${name}`; };
  return [
    run?.status === "done" && run.sources.length > 0 && { label: `Ask this report “${short(question)}”`, icon: "ask", note: "From what the team has read for it",
      run: () => {
        location.hash = `${run.id}/follow`;
        ask(run, view, question).catch((problem) => say(problem.message));
      } },
    { label: `Take a quick look at “${short(question)}”`, icon: "go", note: takes("quick"), run: begin("quick") },
    { label: `Research “${short(question)}”`, icon: "plan", note: takes("normal"), run: begin("normal") },
  ].filter(Boolean);
}

export const commands = (text) => ({ here: offersHere(), always: ALWAYS.filter(({ when }) => !when || when()), ask: asking(text) });
