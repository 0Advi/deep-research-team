/** Reads a report aloud, and marks the part that is being read.
 *
 *  Only voices of this computer are used. Some browsers also have voices that send the text away. */

import { say } from "../dom.js";

const speech = globalThis.speechSynthesis;
export const canRead = Boolean(speech);

let parts = [], at = -1, told = () => {};

export const reading = () => at >= 0;

/** Which language a voice needs, going by the letters. Languages that share ours can't be told apart. */
export function script(text) {
  const [found] = [["ja", /[\u3040-\u30ff]/], ["zh", /[\u4e00-\u9fff]/], ["ko", /[\uac00-\ud7af]/], ["hi", /[\u0900-\u097f]/],
    ["ar", /[\u0600-\u06ff]/], ["he", /[\u0590-\u05ff]/], ["ru", /[\u0400-\u04ff]/], ["el", /[\u0370-\u03ff]/]]
    .filter(([, letters]) => letters.test(text));
  return found?.[0] ?? "";
}

function voice(text) {
  const wanted = script(text), own = speech.getVoices().filter(({ localService }) => localService);
  const speaks = (language) => own.filter(({ lang }) => lang.toLowerCase().startsWith(language));
  const [match] = speaks(wanted || navigator.language.toLowerCase());
  return wanted ? match : match ?? speaks("en")[0] ?? own[0];
}

/** What is said of a part: its text without the numbers of the sources. */
function words(node) {
  const copy = node.cloneNode(true);
  for (const cite of copy.querySelectorAll(".cite")) cite.remove();
  return copy.textContent.trim();
}

/** Mark a part without touching the page, which may be drawn again at any time. */
function mark(part) {
  if (!globalThis.CSS?.highlights) return;
  if (!part) return CSS.highlights.delete("spoken");
  const range = new Range();
  range.selectNodeContents(part);
  CSS.highlights.set("spoken", new Highlight(range));
}

/** Read from the part with this number on. */
function read(from) {
  at = from;
  const part = parts[at], text = part?.isConnected ? words(part) : "";
  if (!part) return silence();
  if (!text) return read(at + 1);
  const chosen = voice(text), speaker = new SpeechSynthesisUtterance(text);
  if (!chosen) {
    silence();
    return say("This computer has no voice for this language.");
  }
  Object.assign(speaker, { voice: chosen, lang: chosen.lang });
  speaker.onend = () => { if (at === from) read(from + 1); };
  speaker.onerror = () => { if (at === from) silence(); };
  mark(part);
  const { top, bottom } = part.getBoundingClientRect();
  if (top < 80 || bottom > innerHeight - 40) part.scrollIntoView({ block: "center" });
  speech.speak(speaker);
}

/** Stop reading. */
export function silence() {
  if (!canRead || !reading()) return;
  at = -1;
  mark(null);
  speech.cancel();
  told();
}

/** Read the report on the page, or stop. `changed` is called whenever one of the two happens. */
export function listen(changed) {
  told = changed;
  if (reading()) return silence();
  speech.cancel(); // whatever another page may have left
  // A list item has its own text in its first child, and the items inside it come later.
  parts = [...document.querySelectorAll("#report .prose .row > :first-child")];
  read(0);
  told();
}
