/** Building and updating the page. Strings always become text nodes, never HTML: most of them come
 *  from the open web or from a model. */

const HANDLERS = ["onclick", "onchange", "oninput", "onkeydown", "onsubmit"];

export const $ = (id) => document.getElementById(id);

function build(node, props, children) {
  for (const [name, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (name.startsWith("on")) node[name] = value;
    else if (name === "vars") style(node, value);
    // Never a javascript: or data: link, whoever wrote the address.
    else if (name === "href" && !/^(https?:\/\/|\/(?!\/)|#)/.test(value)) continue;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...present(children));
  return node;
}

/** Give a node these custom properties and no others. The page's policy forbids setting a style
 *  attribute, but not this. */
function style(node, vars) {
  node.removeAttribute("style");
  for (const [name, value] of Object.entries(vars)) node.style.setProperty(name, value);
}

const present = (nodes) => nodes.flat(Infinity).filter((node) => node != null && node !== false);

/** An element. Props are attributes, or handlers if they start with "on", and `vars` are custom
 *  properties for the style sheet. Empty children are skipped. */
export const el = (tag, props = {}, ...children) =>
  build(document.createElement(tag), props, children);

export const svg = (tag, props = {}, ...children) =>
  build(document.createElementNS("http://www.w3.org/2000/svg", tag), props, children);

/** Make `parent` hold exactly `nodes`, changing as little as possible.
 *
 *  Whatever is already there stays, so focus, selected text, scroll position, typed text and open
 *  <details> survive an update. Siblings are matched by `data-key`, or by position without one. */
export function patch(parent, ...nodes) {
  const focused = document.activeElement;
  match(parent, present(nodes).map((node) => (node instanceof Node ? node : new Text(node))));
  if (focused?.isConnected && focused !== document.activeElement) focused.focus({ preventScroll: true });
}

function match(parent, nodes) {
  const byKey = new Map();
  for (const child of parent.children) {
    if (child.dataset.key) byKey.set(child.dataset.key, child);
  }
  const wanted = new Set(nodes.map((node) => node.dataset?.key));
  let at = parent.firstChild;
  const dropGone = () => {
    while (at?.dataset?.key && !wanted.has(at.dataset.key)) {
      const gone = at;
      at = at.nextSibling;
      gone.remove();
    }
  };
  for (const node of nodes) {
    dropGone();
    const key = node.dataset?.key;
    let old = key ? byKey.get(key) : !at?.dataset?.key && at;
    if (node.parentNode === parent) old = node; // a node that keeps itself up to date
    if (!old || old.nodeName !== node.nodeName) {
      parent.insertBefore(node, at);
      continue;
    }
    if (old === at) at = at.nextSibling;
    else parent.insertBefore(old, at);
    if (old !== node) update(old, node);
  }
  while (at) {
    const gone = at;
    at = at.nextSibling;
    gone.remove();
  }
}

function update(old, fresh) {
  if (!(old instanceof Element)) {
    if (old.data === fresh.data) return;
    // Appending keeps a selection that starts in this text.
    if (fresh.data.startsWith(old.data)) old.appendData(fresh.data.slice(old.data.length));
    else old.data = fresh.data;
    return;
  }
  for (const { name, value } of [...fresh.attributes]) {
    // Once drawn, whether <details> is open is up to the reader.
    if (name === "open" || old.getAttribute(name) === value) continue;
    if (name !== "style") old.setAttribute(name, value);
    else style(old, Object.fromEntries([...fresh.style].map((key) => [key, fresh.style.getPropertyValue(key)])));
  }
  for (const { name } of [...old.attributes]) {
    if (name !== "open" && !fresh.hasAttribute(name)) old.removeAttribute(name);
  }
  for (const name of HANDLERS) old[name] = fresh[name];
  match(old, [...fresh.childNodes]);
}

/** The text of a node as somebody would say it: without the numbers of the sources, and on one line. */
export function textOf(node) {
  const copy = node.cloneNode(true);
  for (const cite of copy.querySelectorAll(".cite")) cite.remove();
  return copy.textContent.replace(/\s+/g, " ").replace(/ (?=[.,;:!?](?:\s|$))/g, "").trim();
}

/** Change text only if it is different, so that screen readers don't repeat it. */
export function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

/** Where an error of this button can be seen. A panel that was drawn again shows other nodes than those
 *  that its buttons know, so then it is the nearest one. */
function visible(error, button) {
  for (let box = button.parentElement; box && !error.isConnected; box = box.parentElement) {
    const found = box.querySelector("[role=alert]");
    if (found) return found;
  }
  return error;
}

/** Run a button's task. Presses during the task are ignored. An error lands in `error`, and the button
 *  shows for a moment that it was this one.
 *  The button is not `disabled`, because that would take the keyboard focus away from it. */
export async function act(button, error, task) {
  if (button.ariaDisabled === "true") return;
  button.ariaDisabled = "true";
  setText(visible(error, button), "");
  try {
    await task();
  } catch (problem) {
    setText(visible(error, button), problem.message);
    button.classList.add("failed");
    setTimeout(() => button.classList.remove("failed"), 4000);
  } finally {
    button.ariaDisabled = null;
  }
}

/** A key handler for text fields: Enter sends, Shift+Enter starts a new line. */
export const onEnter = (send) => (event) => {
  // While someone composes a character, as in Japanese or Chinese, Enter belongs to that.
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  send();
};

/** Ask before something that can't be undone, or is not to be done by accident. Then it is `calm`, and not
 *  red. Resolves to true or false. */
export function confirmed({ title, text, yes, no, calm = false }) {
  const dialog = el("dialog", { "aria-labelledby": "confirm-title", "aria-describedby": "confirm-text" },
    el("form", { method: "dialog" },
      el("h2", { id: "confirm-title" }, title),
      el("p", { id: "confirm-text" }, text),
      el("div", { class: "actions" },
        el("button", { value: "yes", class: calm ? "primary" : "danger" }, yes),
        el("button", { value: "no", autofocus: true }, no))));
  document.body.append(dialog);
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      resolve(dialog.returnValue === "yes");
      dialog.remove();
    });
  });
}

let quiet;
/** A short message at the foot of the page, for things that happen away from where you look. With
 *  `inView`, everyone can already see what it is about, so only screen readers get it. */
export function say(message, inView = false) {
  const line = $("say");
  const leave = () => {
    clearTimeout(quiet);
    line.classList.add("leaving");
    quiet = setTimeout(() => patch(line), 200); // empty once it is out of sight
  };
  // Whoever points at it, or has tabbed to its link, still needs it.
  const stay = () => { quiet = setTimeout(() => (line.matches(":hover, :focus-within") ? stay() : leave()), 8000); };
  clearTimeout(quiet);
  line.className = inView ? "room unseen" : "room";
  patch(line, message);
  line.onclick = leave;
  stay();
}
