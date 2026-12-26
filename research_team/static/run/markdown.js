/** A small Markdown reader. It makes plain data and DOM nodes and never parses HTML, so report text
 *  (which quotes the open web) cannot inject markup. */

import { el } from "../dom.js";

const FENCE = /^\s*```/;
const RULE = /^\s*([-*_])(?:\s*\1){2,}\s*$/;
const HEADING = /^(#{1,6})\s+(.*?)[\s#]*$/;
const ITEM = /^(\s*)(?:[-*+]|(\d+)[.)])\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;
const TABLE = /^\s*\|(.+)\|\s*$/;

/** Split a text into blocks: { tag, text }, { tag: "ul" | "ol", start, items: [{ text, list }] },
 *  { tag: "table", rows: [[cell]] } or { tag: "hr" }. */
export function blocks(source) {
  const found = [];
  let open = null; // the block that the next line may continue
  let lists = []; // the open list and the lists inside it
  const begin = (block) => {
    found.push(block);
    lists = [];
    open = block;
  };
  const extend = (tag, text, glue) => {
    if (open?.tag === tag) open.text += glue + text;
    else begin({ tag, text });
  };
  for (const line of source.split("\n")) {
    if (open?.tag === "pre" && !open.closed) {
      if (FENCE.test(line)) open.closed = true;
      else open.text += `${line}\n`;
      continue;
    }
    const heading = line.match(HEADING), item = line.match(ITEM);
    const quote = line.match(QUOTE), table = line.match(TABLE);
    if (!line.trim()) {
      if (!lists.length) open = null; // a list goes on after an empty line
    } else if (FENCE.test(line)) {
      begin({ tag: "pre", text: "" });
    } else if (RULE.test(line)) {
      begin({ tag: "hr" });
    } else if (heading) {
      begin({ tag: heading[1].length <= 2 ? "h2" : "h3", text: heading[2] });
    } else if (item) {
      addItem(item);
    } else if (quote) {
      extend("blockquote", quote[1], " ");
    } else if (table) {
      const cells = table[1].split("|").map((cell) => cell.trim());
      if (open?.tag !== "table") begin({ tag: "table", rows: [] });
      if (!cells.every((cell) => /^:?-+:?$/.test(cell))) open.rows.push(cells);
    } else if (lists.length && /^\s{2,}/.test(line)) {
      lists.at(-1).items.at(-1).text += ` ${line.trim()}`;
    } else {
      extend("p", line.trim(), " ");
    }
  }
  return found;

  function addItem([, space, n, text]) {
    const list = { tag: n ? "ol" : "ul", start: Number(n ?? 1), indent: space.length, items: [{ text }] };
    while (lists.length > 1 && list.indent < lists.at(-1).indent) lists.pop();
    const last = lists.at(-1);
    if (last && list.indent > last.indent + 1) {
      last.items.at(-1).list = list;
      lists.push(list);
    } else if (last?.tag === list.tag) {
      last.items.push(list.items[0]);
    } else {
      begin(list);
      lists = [list];
    }
  }
}

const INLINE = /\*\*(.+?)\*\*|\*([^*\s][^*]*)\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|<(https?:\/\/[^\s>]+)>|\[(\d+(?:\s*,\s*\d+)*)\]/g;
const LONG_WORD = 24;

/** Put a line of text into `parent`. `cite(n, clause)` makes the node for each citation such as [2], where
 *  `clause` is what stands between it and the citation before. */
function inline(parent, text, cite) {
  let last = 0, since = 0;
  for (const m of text.matchAll(INLINE)) {
    const [all, bold, italic, code, label, href, address, cites] = m;
    const before = text.slice(last, m.index);
    last = m.index + all.length;
    if (cites) {
      // Keep a citation on the same line as the word in front of it.
      const word = before.match(/\S+\s*$/);
      const held = word && word[0].length < LONG_WORD ? word[0] : "";
      const clause = text.slice(since, m.index);
      since = last;
      parent.append(before.slice(0, before.length - held.length),
        el("span", { class: "held" }, held.trimEnd(), cites.split(/\s*,\s*/).map((n) => cite(Number(n), clause))));
      continue;
    }
    parent.append(before);
    if (code) parent.append(el("code", {}, code));
    else if (href || address) {
      parent.append(el("a", { href: href ?? address, target: "_blank", rel: "noopener noreferrer" }, label ?? address));
    }
    else inline(parent.appendChild(el(bold ? "strong" : "em")), bold ?? italic, cite);
  }
  parent.append(text.slice(last));
}

/** A sentence as the fact checker saw it: without its citations. The server cuts and cleans
 *  statements in the same way (verify.py, `cited_statements`), so the two can be compared. */
const plain = (sentence) => sentence.replace(/\b(sources?) \[(\d+(?:\s*,\s*\d+)*)\]/gi, "$1 $2") // "Source [1] says"
  .replace(/\[\d+(?:\s*,\s*\d+)*\]/g, "").replace(/\s+([.,;:!?])/g, "$1").trim();

const isWhole = (text) => ["**", "`"].every((mark) => text.split(mark).length % 2 === 1);
// What ends with a full stop without ending a sentence, as in "Juliet B. Schor"
const SHORT_FORM = /(?:^|[\s(])(?:(?:[A-Z]\.)*[A-Z]|e\.g|i\.e|etc|vs|approx|ca|cf|al|pp?|sec|vol|art|fig|dr|mrs?|ms|prof|st|inc|ltd|co|corp|dept|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.\s*$/i;

function sentences(text) {
  const parts = [];
  for (const piece of text.split(/(?<=[.!?\]]\s+)(?=[A-Z"“(*])/)) {
    // Bold text may run over several sentences. Those stay together.
    if (parts.length && (!isWhole(parts.at(-1)) || SHORT_FORM.test(parts.at(-1)))) parts[parts.length - 1] += piece;
    else parts.push(piece);
  }
  return parts;
}

/** The sentences of a line that cite something: [{ statement, numbers }]. */
export const statements = (text) => sentences(text).map((sentence) => ({ statement: plain(sentence),
  numbers: [...sentence.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)].flatMap(([, list]) => list.split(",").map(Number)) }))
  .filter(({ numbers }) => numbers.length);

/** Fill `parent` with a line of text, sentence by sentence.
 *  `cite(n, statement, clause)` makes the node for a citation. `doubts` maps doubted statements to the id that
 *  their marks in the text get, and `passed` has those that the fact checker is done with. */
export function write(parent, text, cite, { doubts = new Map(), passed = new Set() } = {}) {
  for (const sentence of sentences(text)) {
    const statement = plain(sentence), id = doubts.get(statement);
    const found = (n, clause) => cite(n, statement, clause);
    if (!id && !passed.has(statement)) {
      inline(parent, sentence, found);
      continue;
    }
    const mark = el("span", id ? { class: "doubt", id, tabindex: "-1", "data-kin": id } : { class: "ok" });
    inline(mark, sentence.trimEnd(), found);
    parent.append(mark, " ");
  }
  return parent;
}
