/** Which reports nobody has opened yet. This browser remembers it, from the first time on that the page was here,
 *  so that not everything from before is new. */

const KEY = "read", MOST = 500; // ids that are remembered. Reports that old are no news

function saved() {
  try {
    const { since, ids } = JSON.parse(localStorage.getItem(KEY));
    return { since, ids: new Set(ids) };
  } catch { // nothing there yet
    return { since: Date.now(), ids: new Set() };
  }
}

function save({ since, ids }) {
  localStorage.setItem(KEY, JSON.stringify({ since, ids: [...ids].slice(-MOST) }));
}

/** The ids of the finished runs in a list that are new. */
export function unread(runs) {
  const known = saved();
  if (!localStorage.getItem(KEY)) save(known);
  return new Set(runs.filter(({ id, status, created }) => status === "done" && Date.parse(created) > known.since && !known.ids.has(id))
    .map(({ id }) => id));
}

/** Somebody looks at this report. */
export function markRead(id) {
  const known = saved();
  if (known.ids.has(id)) return;
  known.ids.add(id);
  save(known);
}
