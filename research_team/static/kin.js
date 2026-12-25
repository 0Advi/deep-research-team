/** What belongs together answers together.
 *
 *  Point at something that has a `data-kin`, or tab to it, and everything with the same one gets the class
 *  "kin": a citation, its source in the margin, and every other place that cites it. The style sheets say
 *  what that looks like. To join in, a thing only needs the attribute. */

let pointed = "", lit = [];

/** Mark whatever belongs to `kin`. Without one, mark the same again, because the page was redrawn. */
export function markKin(kin = pointed) {
  pointed = kin;
  for (const node of lit) node.classList.remove("kin");
  lit = kin ? [...document.querySelectorAll(`[data-kin="${CSS.escape(kin)}"]`)] : [];
  for (const node of lit) node.classList.add("kin");
}

export function startKin() {
  const follow = ({ target }) => {
    const kin = target.closest?.("[data-kin]")?.dataset.kin ?? "";
    if (kin !== pointed) markKin(kin);
  };
  document.addEventListener("pointerover", follow);
  document.addEventListener("focusin", follow);
  document.documentElement.addEventListener("pointerleave", () => markKin(""));
}
