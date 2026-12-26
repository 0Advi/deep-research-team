/** The app's icons, and the signs of the team that are made with them.
 *
 *  Every icon is one path of lines on a grid of 20 by 20, drawn with the same pen. They stand beside
 *  words and never replace them, so screen readers skip them all. */

import { el, svg } from "./dom.js";

const ICONS = {
  // The team. The names are the kinds of stages (run/stages.js).
  plan: "M2.5 10H6M6 10C10 10 8 4.5 12 4.5H17M6 10H17M6 10C10 10 8 15.5 12 15.5H17",
  you: "M10 9.5A3.25 3.25 0 1 0 10 3A3.25 3.25 0 1 0 10 9.5M3.75 17C4.2 13.9 6.7 12.25 10 12.25S15.8 13.9 16.25 17",
  round: "M8.5 14A5.5 5.5 0 1 0 8.5 3A5.5 5.5 0 1 0 8.5 14M12.5 12.5L17 17",
  review: "M3 4H17L11.75 10.5V15L8.25 17V10.5Z",
  judge: "M10 3V17M6.5 17H13.5M4 5.5H16M4 5.5L1.75 11A2.3 2.3 0 0 0 6.25 11ZM16 5.5L13.75 11A2.3 2.3 0 0 0 18.25 11Z",
  write: "M3.5 16.5L4.4 12.6L12.9 4.1A1.6 1.6 0 0 1 15.2 4.1L15.9 4.8A1.6 1.6 0 0 1 15.9 7.1L7.4 15.6ZM11.4 5.6L14.4 8.6",
  check: "M3 4.5H12M3 9H9M3 13.5H6.5M9.5 13.25L12.25 16L17.25 10",
  report: "M5 2.75H11.5L15.25 6.5V17.25H5ZM11.25 2.75V6.75H15.25M7.75 10.25H12.5M7.75 13.5H12.5",

  // What a researcher does
  read: "M10 5.5C8.2 4.1 5.8 3.6 2.75 3.75V15.25C5.8 15.1 8.2 15.6 10 17C11.8 15.6 14.2 15.1 17.25 15.25V3.75C14.2 3.6 11.8 4.1 10 5.5ZM10 5.5V17",
  shut: "M5 9H15V16.5H5ZM7 9V6.5A3 3 0 0 1 13 6.5V9",
  match: "M4 12.75C3.4 8.6 4.6 5.7 7.75 4.5M4 9.75H7.75V13.5H4ZM11.75 12.75C11.15 8.6 12.35 5.7 15.5 4.5M11.75 9.75H15.5V13.5H11.75Z",
  think: "M4 10A.7.7 0 1 0 5.4 10A.7.7 0 1 0 4 10M9.3 10A.7.7 0 1 0 10.7 10A.7.7 0 1 0 9.3 10M14.6 10A.7.7 0 1 0 16 10A.7.7 0 1 0 14.6 10",
  again: "M4.25 10A5.75 5.75 0 1 0 6.4 5.5M6.25 2.5V5.75H9.5",

  // How things stand
  rest: "M10 5V10.25L13.25 12.25",
  guard: "M10 2.5L16 4.75V9.5C16 13.1 13.5 15.9 10 17.5C6.5 15.9 4 13.1 4 9.5V4.75ZM7.25 9.75L9.25 11.75L12.75 7.75",
  tick: "M4 10.75L8 14.75L16 5.75",
  cross: "M5 5L15 15M15 5L5 15",
  pause: "M7 5V15M13 5V15",
  alert: "M10 3L18 16.75H2ZM10 8.25V11.75M10 14.1V14.11",

  // What you can do
  go: "M6 3.75L15.5 10L6 16.25Z",
  next: "M4 10H16M11 5L16 10L11 15",
  back: "M16 10H4M9 5L4 10L9 15",
  stop: "M5 5H15V15H5Z",
  add: "M10 4V16M4 10H16",
  undo: "M7.25 3.75L3.5 7.5L7.25 11.25M3.5 7.5H12A4.5 4.5 0 0 1 12 16.5H8",
  pin: "M7 3H13M8 3L7.5 8.25L5 11.25H15L12.5 8.25L12 3M10 11.25V17.25",
  copy: "M7.25 7.25H16.5V16.5H7.25ZM12.75 7.25V3.5H3.5V12.75H7.25",
  sound: "M3.5 8V12H6.5L10.5 15.25V4.75L6.5 8ZM13 7.5A3.5 3.5 0 0 1 13 12.5M15 5.25A6.75 6.75 0 0 1 15 14.75",
  save: "M10 3V12M6.25 8.5L10 12.25L13.75 8.5M3.5 13V16.5H16.5V13",
  print: "M6 7.25V3H14V7.25M6 14H3V7.25H17V14H14M6 11.5H14V17H6Z",
  version: "M6 7V13M6 12.25C6 9 14 11 14 7M6 7A2 2 0 1 0 6 3A2 2 0 1 0 6 7M14 7A2 2 0 1 0 14 3A2 2 0 1 0 14 7M6 17A2 2 0 1 0 6 13A2 2 0 1 0 6 17",
  bin: "M3.5 5.5H16.5M7.5 5.5V3H12.5V5.5M5 5.5L5.75 17H14.25L15 5.5M8.25 8.75V13.75M11.75 8.75V13.75",
  ask: "M3 3.75H17V13.5H9.25L5.5 16.75V13.5H3ZM6.5 7.25H13.5M6.5 10H11",
  eye: "M1.75 10C3.6 6.4 6.4 4.75 10 4.75S16.4 6.4 18.25 10C16.4 13.6 13.6 15.25 10 15.25S3.6 13.6 1.75 10ZM10 12.25A2.25 2.25 0 1 0 10 7.75A2.25 2.25 0 1 0 10 12.25",
  more: "M4 10A.7.7 0 1 0 5.4 10A.7.7 0 1 0 4 10M9.3 10A.7.7 0 1 0 10.7 10A.7.7 0 1 0 9.3 10M14.6 10A.7.7 0 1 0 16 10A.7.7 0 1 0 14.6 10",
  set: "M2.75 6H8.5M13.5 6H17.25M2.75 14H6.5M11.5 14H17.25M11 8.5A2.5 2.5 0 1 0 11 3.5A2.5 2.5 0 1 0 11 8.5M9 16.5A2.5 2.5 0 1 0 9 11.5A2.5 2.5 0 1 0 9 16.5",
  leave: "M8.5 3.25H3.25V16.75H8.5M7.75 10H17M13.25 6.25L17 10L13.25 13.75",
  screen: "M2.5 4H17.5V13.5H2.5ZM7 17H13M10 13.5V17",
  sun: "M10 13.25A3.25 3.25 0 1 0 10 6.75A3.25 3.25 0 1 0 10 13.25M10 1.75V3.5M10 16.5V18.25M1.75 10H3.5M16.5 10H18.25M4.2 4.2L5.4 5.4M14.6 14.6L15.8 15.8M15.8 4.2L14.6 5.4M5.4 14.6L4.2 15.8",
  moon: "M16.75 11.9A7 7 0 1 1 8.1 3.25A5.6 5.6 0 0 0 16.75 11.9Z",

  model: "M6 6H14V14H6ZM8 6V3M12 6V3M8 17V14M12 17V14M6 8H3M6 12H3M17 8H14M17 12H14",
  team: "M7.5 9A2.75 2.75 0 1 0 7.5 3.5A2.75 2.75 0 1 0 7.5 9M2.25 16C2.6 13.2 4.7 11.75 7.5 11.75S12.4 13.2 12.75 16M13 4A2.5 2.5 0 0 1 13 8.75M14.5 11.9C16.3 12.4 17.5 13.8 17.75 16",
  test: "M7.75 3H12.25M8.75 3V8L4 15.4A1.05 1.05 0 0 0 4.9 17H15.1A1.05 1.05 0 0 0 16 15.4L11.25 8V3M6.4 12.25H13.6",

  // Where something is from
  web: "M10 17.25A7.25 7.25 0 1 0 10 2.75A7.25 7.25 0 1 0 10 17.25M2.75 10H17.25M10 2.75C6.6 6.8 6.6 13.2 10 17.25C13.4 13.2 13.4 6.8 10 2.75",
  paper: "M4 3.5H13.5V17H5.75A1.75 1.75 0 0 1 4 15.25ZM13.5 7.5H16.5V15.25A1.5 1.5 0 0 1 13.5 15.25M6.75 6.75H10.75M6.75 9.75H10.75M6.75 12.75H9",
  file: "M5 2.75H11.5L15.25 6.5V17.25H5ZM11.25 2.75V6.75H15.25",
  official: "M2.75 7.5L10 3L17.25 7.5ZM4.75 7.5V14.25M8.25 7.5V14.25M11.75 7.5V14.25M15.25 7.5V14.25M2.75 16.75H17.25",
  university: "M1.75 7.5L10 3.75L18.25 7.5L10 11.25ZM5 9.25V13.5C7.75 15.75 12.25 15.75 15 13.5V9.25M18.25 7.5V12.5",
  press_release: "M3 8V12H6L13.25 15.75V4.25L6 8ZM16 8A3 3 0 0 1 16 12M6 12L7.25 16.5",
  community: "M2.75 3.75H13.25V10.75H7.25L4.5 13.25V10.75H2.75ZM15.25 7H17.25V14H15.75V16.25L13 14H8.75",
};

export const icon = (name) => svg("svg", { class: "icon", viewBox: "0 0 20 20", "aria-hidden": "true" },
  svg("path", { d: ICONS[name], pathLength: 1 })); // so that any of them can draw itself

const STATES = { paused: "pause", failed: "cross" }; // what these say comes before who it is

/** The sign of one of the team. Its colour and icon tell who it is, its shape how it is doing: hollow
 *  before it starts, with a turning ring while it works, full when done, and a diamond for the reader.
 *  Researchers have a `number` instead of an icon. */
export const sign = (kind, state = "done", number = null) =>
  el("span", { class: `sign by-${kind} ${state}`, "aria-hidden": "true" },
    STATES[state] || number === null ? icon(STATES[state] ?? kind) : el("b", {}, number));

/** Lines that come together, in front of the app's name. */
const strands = () => svg("svg", { viewBox: "0 0 36 28", "aria-hidden": "true" },
  svg("path", { class: "by-plan", d: "M0 4C20 4 16 14 36 14" }),
  svg("path", { class: "by-review", d: "M0 24C20 24 16 14 36 14" }),
  svg("path", { class: "by-round", d: "M0 14H36" }));

/** Draw the icons that the page itself asks for. */
export function startIcons() {
  for (const node of document.querySelectorAll("[data-icon]")) node.prepend(icon(node.dataset.icon));
  for (const name of document.querySelectorAll(".brand")) name.prepend(strands());
}
