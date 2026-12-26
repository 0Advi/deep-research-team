/** Tints the words that somebody looked for, where the browser can do it without touching the page. */

let wanted = [];

/** Have these words tinted at the place that somebody goes to next. */
export const seek = (words) => { wanted = words; };

/** Those words, once. */
export function sought() {
  const words = wanted;
  wanted = [];
  return words;
}

/** Tint words in some nodes, and nowhere else. Returns the first place, or nothing if there is none. */
export function tint(nodes, words) {
  if (!globalThis.CSS?.highlights) return null;
  CSS.highlights.delete("found");
  const ranges = [];
  for (const node of words.length ? nodes : []) {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      const all = text.data.toLowerCase();
      if (all.length !== text.length) continue; // some letters get longer, and then the places would be wrong
      for (const word of words) {
        for (let at = all.indexOf(word); at >= 0; at = all.indexOf(word, at + word.length)) {
          const range = new Range();
          range.setStart(text, at);
          range.setEnd(text, at + word.length);
          ranges.push(range);
        }
      }
    }
  }
  if (!ranges.length) return null;
  CSS.highlights.set("found", new Highlight(...ranges));
  return ranges.sort((a, b) => a.compareBoundaryPoints(Range.START_TO_START, b))[0];
}
