/** Numbers, times and dates in words. */

// Dates follow the reader's habits but stay in English, like the rest of the page.
const locale = navigator.language.startsWith("en") ? navigator.language : "en";
const day = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();

export const number = (n) => n.toLocaleString(locale);

export const plural = (n, one, many = `${one}s`) => `${number(n)} ${n === 1 ? one : many}`;

/** "42 s", "12 min" or "1 h 2 min". With `exact`, minutes show their seconds too. */
export function duration(seconds, exact = false) {
  const s = Math.max(0, Math.round(seconds)), min = exact ? Math.floor(s / 60) : Math.round(s / 60);
  // A number stays on one line with its unit.
  if (s < 60) return `${s}\u00a0s`;
  if (min < 60) return `${min}\u00a0min${exact ? ` ${s % 60}\u00a0s` : ""}`;
  return `${Math.floor(min / 60)}\u00a0h ${min % 60}\u00a0min`;
}

/** Two durations as a range: "21 to 31 min", or "about 2 min" if both are the same in words. */
export function range(from, to) {
  const [a, b] = [duration(from), duration(to)], [one, other] = [a, b].map((text) => text.split("\u00a0"));
  if (a === b) return `about ${a}`;
  return one.length === 2 && other.length === 2 && one[1] === other[1] ? `${one[0]} to ${b}` : `${a} to ${b}`;
}

export const time = (date) =>
  new Date(date).toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });

/** "Today at 10:42", "Yesterday at 16:20", "3 Dec" or "3 Dec 2025". */
export function when(value) {
  const date = new Date(value), now = new Date();
  const days = Math.round((day(now) - day(date)) / 86_400_000);
  if (days === 0) return `Today at ${time(date)}`;
  if (days === 1) return `Yesterday at ${time(date)}`;
  const year = date.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return date.toLocaleDateString(locale, { day: "numeric", month: "short", year });
}

/** The date that a source gives, "2023" or "2023-05-01", in words. */
export const published = (date) => (/^\d{4}-\d\d-\d\d$/.test(date)
  ? new Date(`${date}T12:00`).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" })
  : date);

export const shorten = (text, length) =>
  text.length > length ? `${text.slice(0, length).trimEnd()}…` : text;
