/** Motion that explains a change. Where the browser can't show it, or the reader wants no movement, the
 *  change simply happens. */

const GLIDE = { duration: 280, easing: "cubic-bezier(.2, .7, .3, 1)" }; // --glide and --ease in style.css
const PATIENCE = 100; // ms that a change may wait for the browser to be ready to show it

const still = () => document.hidden || matchMedia("(prefers-reduced-motion: reduce)").matches;

function name(node, called) {
  if (!node) return;
  if (called) node.style.setProperty("view-transition-name", called);
  else node.style.removeProperty("view-transition-name");
}

/** Change the whole page: the old one fades into the new.
 *
 *  `from` is something on the old page, and `to()` finds what it turns into on the new one, such as a
 *  question in the list and the title of its report. `change` may be async. Until it is done the page
 *  stands still, so it must not take long. `slowly` is for a moment that may be noticed. */
export async function cross(change, { from = null, to = () => null, slowly = false } = {}) {
  if (!document.startViewTransition || still()) return change();
  let same, late;
  const root = document.documentElement;
  root.classList.toggle("slowly", slowly);
  name(from, "same");
  const crossing = document.startViewTransition(async () => {
    clearTimeout(late);
    name(from);
    await change();
    name(same = to(), "same");
  });
  // It begins with the next frame. On a very busy computer, or in a window that nobody sees, that may take
  // long, and then the change is made without it.
  late = setTimeout(() => crossing.skipTransition(), PATIENCE);
  crossing.ready.catch(() => {}); // skipped, or the next one has begun. The change is made all the same.
  await crossing.finished;
  name(same);
  root.classList.remove("slowly");
}

/** Change the children of a list. Those that are somewhere else afterwards glide there, and new ones fade in.
 *  The one with the key `first` passes in front of the others. */
export function glide(list, change, first) {
  if (still()) return change();
  const place = (child) => child.getBoundingClientRect();
  const id = (child) => child.dataset.key ?? child;
  const before = new Map([...list.children].map((child) => [id(child), place(child)]));
  change();
  const children = [...list.children];
  for (const child of children) for (const move of child.getAnimations()) if (move.id === "glide") move.cancel();
  children.map((child) => [child, before.get(id(child)), place(child)]).forEach(([child, from, to]) => {
    if (to.bottom < 0 || to.top > innerHeight) return; // nobody would see it
    // Something that gets another shape only moves up or down.
    const x = from && Math.abs(from.width - to.width) < 1 ? from.left - to.left : 0, y = from && from.top - to.top;
    if (from && !x && !y) return;
    const z = id(child) === first ? 1 : 0;
    child.animate(from ? { transform: [`translate(${x}px, ${y}px)`, "none"], zIndex: [z, z] } : { opacity: [0, 1] }, GLIDE).id = "glide";
  });
}

/** Put something else in a place. It fades in as a whole, because many things that move at once tell nothing. */
export function exchange(place, change) {
  change();
  if (!still()) place.animate({ opacity: [0, 1] }, { ...GLIDE, duration: 200 });
}
