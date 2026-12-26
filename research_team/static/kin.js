/** What belongs together answers together.
 *
 *  Point at something that has a `data-kin`, or tab to it, and everything with the same one gets the class
 *  "kin": a citation, its source in the margin, and every other place that cites it. The style sheets say
 *  what that looks like. To join in, a thing only needs the attribute. One that belongs to several, such as a
 *  line between two things, names them all. */

let pointed = "", lit = [];

/** Mark whatever belongs to `kin`. Without one, mark the same again, because the page was redrawn. */
export function markKin(kin = pointed) {
  pointed = kin;
  for (const node of lit) node.classList.remove("kin");
  lit = kin ? [...document.querySelectorAll(`[data-kin~="${CSS.escape(kin)}"]`)] : [];
  for (const node of lit) node.classList.add("kin");
}

/** Do something that moves the focus, such as following a link, and leave the light on. */
export function keepKin(change) {
  const kin = pointed;
  change();
  markKin(kin);
}

export function startKin() {
  let x, y;
  const follow = ({ type, target, screenX, screenY }) => {
    if (type === "pointerover") {
      if (screenX === x && screenY === y) return; // the page has moved under a mouse that rests
      [x, y] = [screenX, screenY];
    }
    const kin = target.closest?.("[data-kin]")?.dataset.kin ?? "";
    if (kin !== pointed) markKin(kin);
  };
  document.addEventListener("pointerover", follow);
  document.addEventListener("focusin", follow);
  document.documentElement.addEventListener("pointerleave", () => markKin(""));
}
