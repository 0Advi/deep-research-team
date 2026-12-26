# How it is built

LangGraph holds the team together, FastAPI serves it, and SQLite keeps everything. The page is plain JavaScript
without a build step. Why it is like that is in [decisions.md](decisions.md).

| Folder or file | What is in it |
|---|---|
| `research_team/graph.py` | The team: who works when, and who may send whom back |
| `research_team/researcher.py`, `legwork.py` | A researcher that decides on its tools, and one for small models |
| `research_team/verify.py`, `passages.py`, `sources.py` | Checks and choices that need no model |
| `research_team/guard.py` | Leaves out what pages say to an AI ([security.md](security.md)) |
| `research_team/llm.py`, `models.py` | One small interface over every model, and choosing one |
| `research_team/runs.py`, `server.py` | Runs in the background, their log, and the API |
| `research_team/trace.py` | The recording of every step, and its way to OpenTelemetry |
| `research_team/a2a.py`, `mcp_server.py` | The doors for other agents and tools |
| `research_team/evals/` | The measurements ([evaluation.md](evaluation.md)) |
| `research_team/showcase/` | The page without a server, for a demonstration |
| `research_team/static/` | The page. `run/` has what belongs to a single run |

```mermaid
graph TD
  recall[recall: earlier reports] --> plan
  plan --> approve{approve: you check the plan}
  approve -- feedback --> plan
  approve -- one branch per question --> research[[research, in parallel]]
  research --> collect
  collect -- only the failed ones --> research
  collect --> review
  review -- gaps found --> research
  review --> weigh
  review -. if you asked for it .-> compare[compare: find contradictions]
  compare -- gaps and contradictions --> research
  compare --> settle[settle: judge each contradiction]
  settle --> weigh
  settle -.-> choose
  review -. if you asked for it .-> choose{choose: you pick the evidence}
  choose -- your questions --> research
  choose --> weigh
  weigh[weigh: which source says yes, which no] --> write
  write --> facts[fact check]
  facts --> check[check citations]
  check -- problems, once --> write
  check -- a small model --> repair[repair: only the doubted statements]
  repair --> check
  check --> remember
```

`research` is a subgraph: `agent <-> tools`, then `open_pages`, then `extract`. A new version of a run starts
at `research`, `review`, `compare`, `choose`, `weigh` or `write`, with what it reuses already in its state
(`branch.py`).

## A small model on your computer

Every word that such a model writes costs as much time as eleven that it reads, and most of what it writes are
thoughts. So for models of this size plain code does the legwork (`legwork.py`), and the model only decides:

1. The question goes to the search engine as it is, while the model fills in a form with better words. Searches and
   pages run beside each other, and a slow site is not waited for once there is enough.
2. Plain code finds the sentences that could matter (`passages.py`): by the words of the question, by what the
   search engine quoted from a page, and by who says it. Reviews of many studies, trials and official figures come
   first.
3. The model answers one question about each sentence with one word, yes or no: does it answer the question? The
   app reads how sure it is. That takes half a second. If there is too little, the researcher looks again.
4. Before a sentence from a web site is quoted, the model is also asked whether any part of it says what a report has
   to say ([security.md](security.md)).
5. The same way, it tells which sources say yes and which say no, and whether the quotes support a statement.
   Statements that copy their quote need no check. Doubted ones are put right one by one, or give way to the quote
   itself, because such a model spoils other parts when it writes a whole report anew.

Pages that were read stay on your computer (`shelf.py`), so new research on the same subject is quicker, an answer
can use whole pages, and you can read a quote in its place. They go when no report needs them any more, and the
settings can throw them away. **Look again** reads everything anew.

## Larger models

Some models stop at the search results, and a search result is only a sentence or two of a page. So if
a researcher's model opened fewer than `MIN_PAGES` web pages, 3 by default, `open_pages` tries up to ten of the
results itself. It keeps those that mention most of the question's words, at most one from each publisher,
until the researcher has read five pages. A page that mentions only half as many of them as the best one, or
fewer, counts as off topic. With `MIN_PAGES=0` it is up to the model.

## Papers

Journal articles are searched in [OpenAlex](https://openalex.org), and in Crossref if that doesn't answer. For each
paper, OpenAlex and [Europe PMC](https://europepmc.org) tell what kind of study it is and how often it is cited, and
where a free copy of the full text is (`papers.py`). If the journal is closed, the team reads the abstract and says
so. A page that is closed or gone is read as the [Internet Archive](https://archive.org) kept it. The source says
which copy was read, and of which day.

## What LangGraph does here

| LangGraph feature | Used for | Where |
|---|---|---|
| `Send` | One parallel researcher per question, each with private state | `graph.py`, `fan_out` |
| `Send` from any node | Sending out more researchers for gaps, contradictions and your questions | `graph.py`, `next_round` |
| `interrupt` and `Command(resume=...)` | Approving the plan, choosing the evidence | `graph.py`, `approve` and `choose` |
| `interrupt` after a join | Re-running only the researchers that failed | `graph.py`, `collect` |
| Subgraph | The researcher, with tools or with plain code for a small model | `researcher.py`, `legwork.py` |
| Reducers | Merging findings from parallel branches | `schemas.py` |
| Checkpointer (SQLite) | Continuing after a stop, crash or restart | `runs.py`, `resume` |
| `aupdate_state` with a `Command` | Starting a new version from another run's checkpoint | `runs.py`, `branch` |
| Store (SQLite) | Long-term memory across runs | `recall`, `remember` |
| Custom streaming | Live progress and report text | `emit`, `progress` |
| Retry policies | Rate limits, dropped connections, malformed output | `errors.py` |
| Runtime context | Passing in the model and tools, which also makes tests simple | `researcher.py`, `Deps` |

## What keeps reports honest

Plain code, not a model, does these checks (`verify.py`):

- Each finding needs a quote that really appears in the page the agent read. It may skip a few words, but
  never a "not", and it may not swap words. Others are thrown out, and shown struck through.
- Every figure in a cited statement must appear in the quotes it cites, or in your question. "More than 190" is
  fine if the quote has 198, and whether that is the right figure is then up to the model.
- Each citation must point to a real source. A draft with problems goes back once. Anything still
  wrong is removed or shown as a warning.
- A small writer forgets some citations. A sentence without one gets the sources from which its figures
  and words come, so that it is checked like all others. Otherwise the wrong ones would be the safest.
- If the parts of a sentence cite sources of their own, as in "A rose [1], and B fell [2]", each part is
  compared with its own, and all have to pass. A small model doubts such a sentence if it gets the whole.
- Findings that repeat a quote are dropped, and quotes from a search preview are labelled.
- Each source is labelled with its kind, such as research paper, government or press release, and with its
  date if it gives one. Pages that carry the same text, like copies of one press release, count as one
  source, and so do pages of one publisher (`sources.py`). A statement that cites only copies is listed
  under "Double-check".
- If a run settles disagreements, a statement that repeats the weaker side is doubted when the report never
  cites the other side.

Then a fact-checking agent compares each cited statement with its quotes. Doubtful statements go back
to the writer once, or are put right one by one, and the report shows what changed. Any that remain are underlined
in red, with the reason beside them. If you ask about now and the newest source is old, a warning says so.

This proves a quote exists, not that its source is right or that the claim interprets it well. The
reviewer and the fact checker judge that, and they can be wrong. If the reviewer throws out everything,
the report is written from it all the same, and a warning above it says that the evidence is weak.

A source's kind is judged from its address, the kind of a study from the words of its title and abstract, and its
date is what the page says about itself. Two articles that retell one study in their own words still count as two
sources. So can a copy of which the agent only saw a short search preview. Which side a source takes is a small
model's opinion on single quotes, so look at them.

## From the log to the page

Everything that happens in a run is an event, and the events are saved in the order in which they come. The page of a
run is made from nothing else: it gets the log and then, over the same stream, what is new (`run/state.js`). That is
why a tab can be closed and opened again, why a second one shows the same, and why a finished run can be played back.
What comes many times a second, such as the words of a draft, is streamed and not saved. A replay puts it back from
how it ended (`run/replay.js`).

Beside the log, a recorder listens to LangGraph and LangChain and to everything that the team asks of the web
(`trace.py`). Its spans have the shape of OpenTelemetry, so the same recording makes the time line on the page and
goes to a collector.

The demonstration is this same page. Only the module that asks the server is another one there, and it answers from
recordings (`showcase/api.js`).

## Tests

```bash
uv run pytest
```

```bash
node --test tests/page.test.mjs
```

The first use the rule-based model and a fake internet, so they are free and take a few seconds. The second
test what the page makes of events and reports. They need Node 22 or newer, but no packages.

### Compare models and settings

```bash
uv run python -m research_team.evals reports --count 1
```

This does real research on the questions in `evals/reports.json` with the model that is chosen in the app, so paid
providers charge for it. It scores topics covered, quotes that are real, quotes from pages that were read in full,
statements that passed the fact check, independent sources, time and tokens, and saves everything in
`data/evals`. The same model checks its own statements, so read some reports too. The measurements with a right and a
wrong are in [evaluation.md](evaluation.md).

## CI/CD

Every pull request and every push to `main` runs these checks (`.github/workflows/ci.yml`):

| Check | Fails when |
|---|---|
| Lint and format | `ruff` finds a problem, the lock file is out of date, or the JavaScript does not parse |
| Tests and coverage | A test of the server or the page fails, coverage drops below 80%, or the demonstration can't be built |
| Dependency audit | A dependency has a known vulnerability |
| Container starts | The image does not build, or the app in it does not answer |
| Quality gate | Any check above did not pass |

After the gate passes on `main`, the image is published to `ghcr.io/0advi/deep-research-team`. Nothing is
deployed to a server. The demonstration only goes to GitHub Pages if somebody starts `demo.yml` by hand. Dependabot
proposes updates weekly.
