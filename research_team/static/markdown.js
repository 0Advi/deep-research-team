/** A small Markdown renderer that builds DOM nodes and never parses HTML, so report text
 *  (which quotes the open web) cannot inject markup. Citations like [2] become buttons. */

const INLINE = /\*\*(.+?)\*\*|\*([^*\s][^*]*)\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|\[(\d+(?:\s*,\s*\d+)*)\]/g;

function inline(parent, text, onCite) {
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const before = text.slice(last, m.index);
    const lastWord = m[6] && before.match(/\S+\s*$/);
    parent.append(lastWord ? before.slice(0, lastWord.index) : before);
    last = m.index + m[0].length;
    const [, bold, italic, code, label, href, cites] = m;
    if (cites) {
      const group = document.createElement("span"); // keeps a citation on its word's line
      group.style.whiteSpace = "nowrap";
      if (lastWord) group.append(lastWord[0].trimEnd());
      parent.append(group);
      for (const n of cites.split(/\s*,\s*/)) {
        const button = document.createElement("button");
        button.className = "cite";
        button.textContent = n;
        button.setAttribute("aria-label", `Show source ${n}`);
        button.onclick = () => onCite(n, button);
        group.append(button);
      }
      continue;
    }
    const node = document.createElement(bold ? "strong" : italic ? "em" : code ? "code" : "a");
    if (code) node.textContent = code;
    else if (href) Object.assign(node, { href, textContent: label, target: "_blank", rel: "noopener noreferrer" });
    else inline(node, bold || italic, onCite);
    parent.append(node);
  }
  parent.append(text.slice(last));
}

export function markdown(source, onCite) {
  const blocks = [];
  let list = null, paragraph = null;
  const add = (tag, text) => {
    const node = document.createElement(tag);
    inline(node, text, onCite);
    return node;
  };
  const flush = () => {
    if (paragraph) blocks.push(add("p", paragraph.join(" ")));
    paragraph = null;
  };
  for (const line of source.split("\n")) {
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    const item = line.match(/^\s*(?:[-*+]|(\d+)[.)])\s+(.*)$/);
    if (heading) {
      flush(); list = null;
      blocks.push(add(heading[1].length <= 2 ? "h2" : "h3", heading[2]));
    } else if (item) {
      flush();
      const tag = item[1] ? "OL" : "UL";
      if (list?.tagName !== tag) blocks.push(list = document.createElement(tag));
      list.append(add("li", item[2]));
    } else if (!line.trim()) {
      flush();
    } else {
      list = null;
      (paragraph ??= []).push(line.trim());
    }
  }
  flush();
  return blocks;
}
