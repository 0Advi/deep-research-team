import { markdown } from "./markdown.js";

const $ = (id) => document.getElementById(id);

/** Build an element. Text always goes in as text, never as HTML: it comes from the web. */
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}

async function api(path, options = {}) {
  if (options.json) {
    options.body = JSON.stringify(options.json);
    options.headers = { "Content-Type": "application/json" };
  }
  const response = await fetch(`/api/${path}`, options).catch(() => {
    throw new Error("The server is not answering. Check that it is still running.");
  });
  const body = await response.text();
  if (!response.ok) {
    if (response.status === 401 && path !== "session") await lock();
    let detail;
    try { detail = JSON.parse(body).detail; } catch { /* not JSON */ }
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status}).`);
  }
  return body ? JSON.parse(body) : null;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const post = (path, json) => api(path, { method: "POST", json });

/* ---------- One run, rebuilt from its event log ---------- */

let runs = [];
let current = null; // { id, source, ...what the events say }
const openLanes = new Set();

function blank(run) {
  return { id: run.id, question: run.question, status: run.status, error: "", memories: [],
    approval: null, rounds: [], lanes: {}, reviews: {}, rejected: {}, draft: "", sources: [],
    report: null, warnings: [], doubts: [], answers: [],
    writing: false, checking: false, tokens: 0, seconds: 0 };
}

const reducers = {
  status(v, e) {
    v.status = e.status;
    v.error = e.error || "";
    if (e.status !== "running") v.writing = v.checking = false;
  },
  memories(v, e) { v.memories = e.items; },
  approval(v, e) { v.approval = e.questions; },
  round(v, e) {
    v.rounds[e.round - 1] = e.questions;
    for (const q of e.questions) v.lanes[q.id] = { stage: "queued", findings: null };
  },
  progress(v, e) { Object.assign(v.lanes[e.id], { stage: e.stage, detail: e.detail }); },
  findings(v, e) { v.lanes[e.id] = { stage: "done", findings: e.findings, note: e.note }; },
  review(v, e) { v.reviews[e.round] = e; Object.assign(v.rejected, e.rejected); },
  draft_start(v, e) { v.draft = ""; v.sources = e.sources; v.writing = true; v.checking = false; },
  draft(v, e) { v.draft = e.replace ? e.text : v.draft + e.text; v.writing = true; },
  fact_check(v) { v.checking = true; },
  rewrite(v) { v.writing = true; v.checking = false; },
  report(v, e) { Object.assign(v, { report: e.report, sources: e.sources, warnings: e.warnings,
    doubts: e.doubts ?? [], writing: false, checking: false }); },
  answer(v, e) { v.answers.push(e); },
  usage(v, e) { v.tokens += e.input + e.output; v.seconds += e.seconds ?? 0; },
};

let scheduled = false;
function schedule() {
  if (scheduled) return;
  scheduled = true;
  setTimeout(() => { scheduled = false; if (current) render(); }, 40);
}

function openRun(run) {
  current?.source.close();
  openLanes.clear();
  $("follow-up").value = $("follow-note").textContent = "";
  current = blank(run);
  const view = current;
  view.source = new EventSource(`/api/runs/${run.id}/events`);
  view.source.onmessage = (message) => {
    const event = JSON.parse(message.data);
    reducers[event.type]?.(view, event);
    if (event.type === "approval") fillPlan(event.questions);
    if (event.type === "status") {
      const listed = runs.find((r) => r.id === view.id);
      if (listed) listed.status = event.status;
    }
    schedule();
  };
  view.source.onerror = () => {
    // A closed stream may mean the session ended. This call shows the sign-in page if so.
    if (view.source.readyState === EventSource.CLOSED) api("info").catch(() => {});
  };
  view.source.addEventListener("end", () => view.source.close());
  $("ask").hidden = true;
  $("run").hidden = false;
  location.hash = run.id;
  render();
  renderRuns();
}

function showAsk() {
  current?.source.close();
  current = null;
  $("ask").hidden = false;
  $("run").hidden = true;
  history.replaceState(null, "", location.pathname);
  renderRuns();
  $("question").focus();
}

/* ---------- Drawing ---------- */

const duration = (s) => (s < 90 ? plural(s, "second") : plural(Math.round(s / 60), "minute"));

function statusText(v) {
  if (v.status === "waiting") return "Waiting for you to check the plan";
  if (v.status === "stopped") return "Stopped. You can continue where it left off";
  if (v.status === "failed") return "Something went wrong";
  if (v.status === "done") {
    return `Finished with ${plural(v.sources.length, "source")}` +
      (v.seconds ? `, ${duration(v.seconds)} of work` : "") +
      (v.tokens ? `, ${v.tokens.toLocaleString()} tokens` : "");
  }
  if (v.checking) return "Checking each statement against its quotes";
  if (v.writing) return "Writing the report";
  if (!v.rounds.length) return "Planning";
  const lanes = v.rounds.at(-1).map((q) => v.lanes[q.id]);
  return lanes.every((l) => l.findings) ? "Reviewing the evidence" : "Researching";
}

function render() {
  const v = current;
  const running = v.status === "running";
  $("title").textContent = v.question;
  if ($("status").textContent !== statusText(v)) $("status").textContent = statusText(v);
  $("status").className = running ? "working" : "";
  $("error").textContent = v.error;
  $("stop").hidden = !running;
  $("resume").hidden = !["stopped", "failed"].includes(v.status);
  $("download").hidden = v.report === null;
  $("download").href = `/api/runs/${v.id}/report.md`;
  $("approval").hidden = v.status !== "waiting";
  renderMemories(v);
  renderReport(v);
  renderFollow(v);
  renderFlow(v);
}

function renderMemories(v) {
  if (!v.memories.length || $("memories").childElementCount) {
    if (!v.memories.length) $("memories").replaceChildren();
    return;
  }
  $("memories").replaceChildren(el("details", {},
    el("summary", { textContent: `Planned with ${plural(v.memories.length, "earlier report")} in mind` }),
    el("ul", {}, ...v.memories.map((m) =>
      el("li", {}, el("strong", { textContent: m.question }), el("p", { textContent: m.summary }))))));
}

function fillPlan(questions) {
  $("plan").replaceChildren(...questions.map((q, i) => {
    const input = el("input", { value: q.question, maxLength: 1000 });
    input.setAttribute("aria-label", `Question ${i + 1}`);
    return el("li", {}, input, el("p", { className: "note", textContent: q.why }));
  }));
  $("feedback").value = "";
}

const SVG = "http://www.w3.org/2000/svg";
function fork(count, live, join) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "fork");
  svg.setAttribute("viewBox", "0 0 100 10");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  for (let i = 0; i < count; i++) {
    const x = ((i + 0.5) * 100) / count;
    const [from, to] = join ? [x, 50] : [50, x];
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", `M${from} 0C${from} 6 ${to} 4 ${to} 10`);
    if (live(i)) path.setAttribute("class", "live");
    svg.append(path);
  }
  return svg;
}

function sourceLink(url, title) {
  if (!/^https?:\/\//.test(url)) return el("span", { textContent: title });
  return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", textContent: title });
}

const STAGES = {
  queued: "Waiting to start", thinking: "Deciding what to do next",
  searching: "Searching", reading: "Reading", checking: "Checking",
  failed: "Failed. Continue the run to try this one again",
};

function laneStatus(lane, v) {
  if (lane.findings) {
    const kept = lane.findings.filter((f) => f.verified && !v.rejected[f.id]).length;
    if (!lane.findings.length) return lane.note || "Found nothing usable";
    const out = lane.findings.length - kept;
    return `${plural(kept, "finding")} kept` + (out ? `, ${out} thrown out` : "");
  }
  return STAGES[lane.stage] + (lane.detail ? `: ${lane.detail}` : "");
}

function finding(f, v) {
  const why = !f.verified ? "Thrown out: this quote is not in the source" :
    v.rejected[f.id] ? `Thrown out: ${v.rejected[f.id]}` : null;
  const quote = el("blockquote", {}, why ? f.quote : el("mark", { textContent: f.quote }));
  return el("div", { className: `finding ${why ? "out" : ""}` },
    f.claim === f.quote ? null : el("p", { textContent: f.claim }),
    quote,
    why ? el("p", { className: "why-out", textContent: why }) : null,
    f.url ? sourceLink(f.url, f.title) : null,
    f.preview ? el("p", { className: "note", textContent: "From a search result or abstract. The full text was not read" }) : null);
}

function laneView(q, v) {
  const lane = v.lanes[q.id];
  const live = v.status === "running" && !lane.findings && !["queued", "failed"].includes(lane.stage);
  const node = el("div", { className: `lane ${lane.findings ? "finished" : live ? "live" : ""}` },
    el("h3", { textContent: q.question }),
    el("p", { className: "now", textContent: laneStatus(lane, v) }));
  if (lane.findings?.length) {
    const details = el("details", { open: openLanes.has(q.id) },
      el("summary", { textContent: "See the evidence" }),
      ...lane.findings.map((f) => finding(f, v)));
    details.addEventListener("toggle", () => openLanes[details.open ? "add" : "delete"](q.id));
    node.append(details);
  }
  return node;
}

let flowKey = "";
function renderFlow(v) {
  // The flow does not change while the report streams, so leave it (and any focus) alone.
  const key = JSON.stringify([v.id, v.status, v.report === null, v.rounds, v.lanes, v.reviews]);
  if (key === flowKey) return;
  flowKey = key;
  if (!v.rounds.length) return $("flow").replaceChildren();
  const parts = [el("h2", { textContent: v.report === null ? "Researchers at work" : "How it was researched" })];
  v.rounds.forEach((questions, i) => {
    const review = v.reviews[i + 1];
    const live = (n) => v.status === "running" && !v.lanes[questions[n].id].findings;
    const lanes = el("div", { className: "lanes" }, ...questions.map((q) => laneView(q, v)));
    lanes.style.setProperty("--n", questions.length);
    parts.push(fork(questions.length, live, false), lanes,
      fork(questions.length, () => false, true));
    let text = review ? review.assessment : "The review starts when every researcher is done.";
    if (v.rounds[i + 1]) text += " Sent back to fill the gaps:";
    parts.push(el("p", { className: "join", textContent: text }));
  });
  $("flow").replaceChildren(...parts);
}

function doubtList(doubts) {
  return el("details", { className: "doubts", open: true },
    el("summary", { textContent: `Double-check ${plural(doubts.length, "statement")}` }),
    el("ul", {}, ...doubts.map((d) => el("li", {},
      el("p", { textContent: d.statement }), el("p", { className: "note", textContent: d.reason })))));
}

let followKey = "";
function renderFollow(v) {
  $("follow").hidden = v.status !== "done" || !v.sources.length;
  const key = JSON.stringify([v.id, v.answers]);
  if (key === followKey) return;
  followKey = key;
  $("answers").replaceChildren(...v.answers.map((a) => el("div", { className: "answer" },
    el("h3", { textContent: a.question }),
    el("div", { className: "prose" }, ...markdown(a.text, showSource)),
    a.doubts.length ? doubtList(a.doubts) : null)));
}

/** Open the quotes behind a citation. */
function showSource(n, button) {
  const item = $("report").querySelector(`[data-source="${n}"]`);
  const details = item?.querySelector("details");
  if (!details) return;
  details.open = true;
  item.scrollIntoView({ block: "nearest" });
  for (const b of $("run").querySelectorAll(".cite")) b.setAttribute("aria-expanded", b === button);
}

let reportKey = "";
function renderReport(v) {
  const text = v.report ?? v.draft;
  const key = JSON.stringify([v.id, text, v.warnings, v.doubts, v.report === null]);
  if (key === reportKey) return;
  reportKey = key;
  if (!text) return $("report").replaceChildren();
  const sources = v.sources.map((s) => {
    const item = el("li", {}, `${s.n}. `, sourceLink(s.url, s.title),
      el("details", {}, el("summary", { textContent: "Quotes used" }),
        ...s.evidence.map((e) => el("blockquote", {}, el("mark", { textContent: e.quote })))));
    item.dataset.source = s.n;
    return item;
  });
  $("report").replaceChildren(
    ...(v.warnings.length
      ? [el("p", { className: "warnings", textContent: `Read with care. ${v.warnings.join(". ")}.` })] : []),
    ...(v.doubts.length && v.report !== null ? [doubtList(v.doubts)] : []),
    el("div", { className: "prose" }, ...markdown(text, showSource)),
    sources.length ? el("div", { className: "sources" },
      el("h2", { textContent: "Sources" }), el("ul", {}, ...sources)) : "");
}

function renderRuns() {
  $("runs").replaceChildren(...(runs.length ? runs.map((run) => {
    const button = el("button", { textContent: run.question, onclick: () => openRun(run) });
    if (current?.id === run.id) button.setAttribute("aria-current", "true");
    return el("li", {}, button);
  }) : [el("li", { className: "note", textContent: "Questions you ask will be listed here." })]));
}

async function loadDocuments() {
  const documents = await api("documents");
  $("documents").replaceChildren(...(documents.length ? documents.map((d) => {
    const remove = el("button", { className: "remove", textContent: "Remove", onclick: act(async () => {
      if (!confirm(`Remove ${d.name}?`)) return;
      await api(`documents/${d.id}`, { method: "DELETE" });
      await loadDocuments();
    }) });
    remove.setAttribute("aria-label", `Remove ${d.name}`);
    return el("li", {}, el("span", { textContent: d.name }), remove);
  }) : [el("li", { className: "note", textContent: "Files you add are searched along with the web." })]));
}

/* ---------- Actions ---------- */

/** Wrap a handler so its errors show up where the user is looking. */
function act(handler) {
  return async (event) => {
    event?.preventDefault?.();
    try { await handler(event); } catch (error) {
      if (current) $("error").textContent = error.message;
      else alert(error.message);
    }
  };
}

$("new").onclick = showAsk;
$("ask").onsubmit = act(async () => {
  const run = await post("runs", { question: $("question").value, auto_approve: $("auto").checked });
  runs.unshift(run);
  $("question").value = "";
  openRun(run);
});
$("approval").onsubmit = act(async () => {
  const questions = [...$("plan").querySelectorAll("input")].map((i) => i.value.trim()).filter(Boolean);
  if (!questions.length) throw new Error("Keep at least one question.");
  await post(`runs/${current.id}/plan`, { action: "approve", questions });
});
$("revise").onclick = act(async () => {
  await post(`runs/${current.id}/plan`, { action: "revise", feedback: $("feedback").value });
});
$("feedback").onkeydown = (event) => {
  if (event.key === "Enter") { event.preventDefault(); $("revise").click(); }
};
$("follow-form").onsubmit = act(async () => {
  const view = current, question = $("follow-up").value;
  const buttons = $("follow-form").querySelectorAll("button");
  buttons.forEach((b) => { b.disabled = true; });
  $("follow-note").textContent = "Reading the evidence. A local model can take several minutes.";
  try {
    const answer = await post(`runs/${view.id}/ask`, { question });
    view.answers.push(answer);
    if (view === current) { $("follow-up").value = ""; $("follow-note").textContent = ""; schedule(); }
  } catch (error) {
    if (view === current) $("follow-note").textContent = error.message;
  } finally { buttons.forEach((b) => { b.disabled = false; }); }
});
$("dig").onclick = act(async () => {
  if (!$("follow-form").reportValidity()) return;
  const run = await post("runs", { question: $("follow-up").value, follows: current.id });
  runs.unshift(run);
  openRun(run);
});
$("stop").onclick = act(() => post(`runs/${current.id}/stop`));
$("resume").onclick = act(async () => {
  await post(`runs/${current.id}/resume`);
  openRun({ ...runs.find((r) => r.id === current.id), status: "running" });
});
$("delete").onclick = act(async () => {
  if (!confirm("Delete this run and its report? This can't be undone.")) return;
  const { id } = current;
  await api(`runs/${id}`, { method: "DELETE" });
  runs = runs.filter((r) => r.id !== id);
  showAsk();
});
$("file").onchange = async () => {
  const [file] = $("file").files;
  if (!file) return;
  $("upload-note").textContent = `Adding ${file.name}`;
  const body = new FormData();
  body.append("file", file);
  try {
    await api("documents", { method: "POST", body });
    $("upload-note").textContent = `Added ${file.name}`;
    await loadDocuments();
  } catch (error) { $("upload-note").textContent = error.message; }
  $("file").value = "";
};

/* ---------- Signing in ---------- */

let settingUp = false;

async function lock() {
  current?.source.close();
  current = null;
  // Leave nothing private in the page behind the sign-in form.
  for (const id of ["runs", "documents", "report", "flow", "answers", "memories", "plan", "title"]) {
    $(id).replaceChildren();
  }
  runs = [];
  flowKey = reportKey = followKey = "";
  const session = await api("session");
  settingUp = session.can_set_up;
  $("sign-in-title").textContent = settingUp ? "Choose a password" : "Sign in";
  $("sign-in-button").textContent = settingUp ? "Save password" : "Sign in";
  $("sign-in-note").textContent = settingUp
    ? "Use at least 12 characters. You will need it each time you sign in."
    : session.has_password ? "" : "No password is set yet. Set one on the server: python -m research_team.password";
  $("password").autocomplete = settingUp ? "new-password" : "current-password";
  $("password").minLength = settingUp ? 12 : 0;
  $("sign-in-error").textContent = "";
  document.body.classList.add("locked");
  $("sign-in").hidden = false;
  $("password").focus();
}

async function unlock() {
  const [info, listed] = await Promise.all([api("info"), api("runs"), loadDocuments()]);
  runs = listed;
  $("model").textContent = info.provider === "demo" ? "Demo mode, no AI model" : `Using ${info.model}` +
    (info.research_model ? `, with ${info.research_model} for the researchers` : "");
  $("demo-note").hidden = info.provider !== "demo";
  $("sign-in").hidden = true;
  document.body.classList.remove("locked");
  const linked = runs.find((r) => r.id === location.hash.slice(1));
  if (linked) openRun(linked); else showAsk();
}

$("sign-in").onsubmit = async (event) => {
  event.preventDefault();
  $("sign-in-button").disabled = true;
  try {
    await post(settingUp ? "setup" : "session", { password: $("password").value });
    $("password").value = "";
    await unlock();
  } catch (error) { $("sign-in-error").textContent = error.message; }
  $("sign-in-button").disabled = false;
};
$("sign-out").onclick = act(async () => {
  await api("session", { method: "DELETE" });
  await lock();
});

const session = await api("session");
if (session.signed_in) await unlock(); else await lock();
