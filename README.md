# Research team

[![CI/CD](https://github.com/0Advi/deep-research-team/actions/workflows/ci.yml/badge.svg)](https://github.com/0Advi/deep-research-team/actions/workflows/ci.yml)

Ask a question and a team of AI agents researches it in parallel, checks the evidence, and writes a
report where every citation links to a quote. Built with LangGraph, FastAPI and plain JavaScript.

## Run it

You need [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env
```

```bash
uv run python -m research_team
```

Open http://localhost:8000 and choose a password. To change it later, or if you forget it, run
`uv run python -m research_team.password`, which also signs out every browser.

The app starts in **demo mode**, which needs no key: searches are real, but simple rules stand in for the
model, so reports are only copied sentences. For real reports, choose a model on the page **Models**.

### Choose a model

**On this computer.** With [Ollama](https://ollama.com/download) installed, the page lists its models, says
which others fit your memory, and downloads them. They are free, and nothing you ask leaves the computer. They
also make more mistakes than large ones. On an M1 Mac with 8 GB of memory, `qwen3:4b` took between 83 and 125
seconds for a quick look, and 5.5 minutes for a report on 3 questions with 1 round. The page says if a model
needs a newer Ollama. Take that seriously: with an older one, some ignore the forms that the team fills in,
without an error.

**From a provider.** Paste a key for Claude, OpenAI, Google Gemini, OpenRouter, Groq or DeepSeek, or connect a
server of your own that has an API like OpenAI's, such as LM Studio. Gemini, OpenRouter and Groq can be used
for free up to a limit. Your questions and the pages that the team reads go to the provider. Passages from
your documents don't, unless you tick the box for it.

**Try it out** gives a model one small task with a known result: does it search, does it keep to the forms,
and does it copy quotes word for word, or, for a small one, can it tell which sentences answer a question? The
researchers can have a model of their own, because they do most of
the reading. Each question can also go to another model, and so can a stopped run or a new version.

The lists come from `research_team/catalog.json`. To add a provider with an API like OpenAI's, add an entry
there. Keys are kept in `data/models.json`, which only you can read, and the page never shows them again.
What you choose in the app comes before `.env`, where a model can be set too (`LLM_PROVIDER`, `LLM_MODEL`,
`RESEARCH_MODEL`). Claude Opus 5.6 requires 30-day data retention; if your organization has zero data
retention, use `claude-opus-5-5`. If Claude's safety system declines a request, the API retries it on a
fallback model.

### Ask

- **Quick, Normal or Thorough.** A quick look has one researcher, no plan and no reviewer. Normal research
  follows `MAX_QUESTIONS`, `MAX_ROUNDS` and `MAX_STEPS`, and thorough research does more of each. The page says
  how long your last reports took. A run also pauses when it reaches `MAX_TOKENS`.
- **Where the team looks.** Switch off the web, journal articles or your documents, keep to some web sites, or
  leave some out.
- **Pages of your choice.** If your question contains the address of a page, every researcher starts from it.
  You can also add a page to your documents, next to PDF, Word, HTML and text files, and drop whole folders.
- **In line.** A model on your computer does one run at a time. Further questions wait for their turn, also
  across a restart. While the team works, a Mac doesn't fall asleep on its own.
- **Write it now.** Once somebody has come back with evidence, you can have the report written from what is
  there. The rest becomes open questions.
- **Many questions at once.** Paste a list with one question on each line, and each gets a report of its own.
- **Asked before?** If you have a report on something similar, the page says so while you type. Asking that
  report takes less than a new one.

While the team works, the page shows what it knows so far and how long your last reports took. The draft is
inked statement by statement, as the fact checker goes through it.

### Use a report

Below the short answer, a box tells what the report rests on: which sources say yes and which say no, or how much
it leans on each of them, what kind they are, how many statements passed the fact check, and what was put right.

Every number in the text opens the quote behind it, with what stands before and after it in the source. The arrows
lead from one to the next, and **Look at the other 3** goes through the doubtful statements only. **Read it in its
place** shows the page as the team has read it, beside the report. **Open the page at this quote** has your browser
go to the words on the real page.

**Find**, or ⌘K, searches your reports, their quotes, your questions and your documents, and Enter goes to the very
passage. It also has everything that you can do on a page.

**Listen** reads the report aloud with a voice of your computer. **Save** makes a web page that shows the quotes
anywhere, Markdown, a PDF, or the sources as BibTeX for Zotero and others. The sources can be shown as a table that
tells which of them answers which question. **Check the quotes again** opens the pages behind a report and tells
whether the quotes are still there.

**Look again** researches the same question anew, now or every day, week or month. It tells which sources are new,
which are gone, and which pages give other figures by now. That works while the app is running, and what was missed
is made up for.

When a report is done, you can ask questions about it. **Answer from this evidence** looks through everything that
the team has read for it. Mark some words in the text to ask about just those. **Start new research** plans a new
run that knows about the first.

Safari and Chrome can put the page into the Dock as an app of its own. Its icon shows how many things wait for you.

### Choose the evidence yourself

Tick **Let me choose the evidence before the report is written** when you ask, and the run also pauses
between the review and the report (`choose_evidence` in the API). It shows every finding whose quote is
real, and what the reviewer set aside and why. Leave out a finding or a whole source, take back what the
reviewer set aside, or insist on a quote that the report must cite. You can also add questions: they are
researched first, without the sources you left out completely, and then you choose again.

Your choice outranks the reviewer's, but a quote that failed the check stays out. If the writer ignores
what you insist on twice, the report says so. The downloaded report lists what you left out.

### Make a new version of a report

Under **Make a new version**, a finished, failed or stopped run can be the start of another one
(`POST /api/runs/{id}/branch` in the API). Change its list of questions, leave out sources, or change
nothing and have it written again, for example with another model. What was already found is reused, so
only new questions get a researcher. If something is gone, the reviewer looks at the rest again, but it
adds no questions of its own. If one researcher keeps failing, a version without its question still gives
you a report.

The first run stays as it is, and you can delete either one without the other. Reused quotes are not read
again, so a page may have changed since.

### Settle disagreements between sources

Tick **Look into disagreements between sources**, and a run also looks for findings that can't both be true
(`settle_disagreements` in the API). Each case gets a researcher of its own in the next round, who knows
both sides and looks for the original data or for what explains the difference. A judge then says which side
is better supported, that both can be right, or that the evidence doesn't settle it. The report lists every
case with both sides, the ruling and its reason.

This costs more, so it is off by default: one call to compare the findings of each round, up to three more
researchers in the next one, and one call to judge each case. Once `MAX_ROUNDS` is used up, cases are judged
without more research. If a step of it fails, the
report is written without it. You can also ask for it in a new version of a finished report. A ruling is a
model's opinion, so read both quotes.

### Find documents by meaning

By default, document search only matches words, so "rent" does not find "lease". Choose a small model for it
at the end of the page **Models** to match meaning as well. The two rankings are merged, and documents you
already added are included the next time you search. `EMBED_MODEL` in `.env` does the same.

### Use it from other AI tools

The research team is also an MCP server. In Claude Code, for example:

```bash
claude mcp add research-team -- uv --directory "$PWD" run python -m research_team.mcp_server
```

It offers `research`, `search_documents`, `list_reports` and `read_report`. It uses the model that is chosen
in the app, so `research` costs money with a paid provider. Reports made this way go to the tool that asked and are not
listed in the web app.

### In a container

```bash
docker build -t research-team .
```

```bash
docker run --rm -it -v research-data:/app/data research-team python -m research_team.password
```

```bash
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env -v research-data:/app/data research-team
```

The container won't start until a password is set. To reach Ollama on your own computer
from Docker Desktop, add `-e OLLAMA_HOST=http://host.docker.internal:11434`.

## How it works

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

### A small model on your computer

Every word that such a model writes costs as much time as eleven that it reads, and most of what it writes are
thoughts. So for models of this size plain code does the legwork (`legwork.py`), and the model only decides:

1. The question goes to the search engine as it is, while the model fills in a form with better words. Searches and
   pages run beside each other, and a slow site is not waited for once there is enough.
2. Plain code finds the sentences that could matter (`passages.py`): by the words of the question, by what the
   search engine quoted from a page, and by who says it. Reviews of many studies, trials and official figures come
   first.
3. The model answers one question about each sentence with one word, yes or no: does it answer the question? The
   app reads how sure it is. That takes half a second. If there is too little, the researcher looks again.
4. The same way, it tells which sources say yes and which say no, and whether the quotes support a statement.
   Statements that copy their quote need no check. Doubted ones are put right one by one, or give way to the quote
   itself, because such a model spoils other parts when it writes a whole report anew.

Pages that were read stay on your computer (`shelf.py`), so new research on the same subject is quicker, an answer
can use whole pages, and you can read a quote in its place. They go when no report needs them any more, and the
settings can throw them away. **Look again** reads everything anew.

### Larger models

Some models stop at the search results, and a search result is only a sentence or two of a page. So if
a researcher's model opened fewer than `MIN_PAGES` web pages, 3 by default, `open_pages` tries up to ten of the
results itself. It keeps those that mention most of the question's words, at most one from each publisher,
until the researcher has read five pages. A page that mentions only half as many of them as the best one, or
fewer, counts as off topic. With `MIN_PAGES=0` it is up to the model.

### Papers

Journal articles are searched in [OpenAlex](https://openalex.org), and in Crossref if that doesn't answer. For each
paper, OpenAlex and [Europe PMC](https://europepmc.org) tell what kind of study it is and how often it is cited, and
where a free copy of the full text is (`papers.py`). If the journal is closed, the team reads the abstract and says
so. A page that is closed or gone is read as the [Internet Archive](https://archive.org) kept it. The source says
which copy was read, and of which day.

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

### What keeps reports honest

Plain code, not a model, does these checks (`verify.py`):

- Each finding needs a quote that really appears in the page the agent read. It may skip a few words, but
  never a "not", and it may not swap words. Others are thrown out, and shown struck through.
- Every figure in a cited statement must appear in the quotes it cites, or in your question.
- Each citation must point to a real source. A draft with problems goes back once. Anything still
  wrong is removed or shown as a warning.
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

### Security

Web pages can contain text that tries to steer an agent. Agents can only open URLs that a search
returned, and the reader refuses private network addresses, including through redirects. The page shows
that text as plain text, and its Content-Security-Policy blocks every script that isn't the app's own.

Keys for models are only sent to their own provider, and an address without HTTPS is only accepted on your own
network. A Word file or an article in XML can't make the app load anything else. A saved web page of a report
runs no scripts and loads nothing.

There is one owner with one password (`auth.py`). Everything except the page and the sign-in calls needs a
session. The password is stored as a scrypt hash, sessions last 30 days and are stored hashed, and five
wrong passwords from one address mean a minute's wait. Anyone who signs in sees every run and document.

By default the app listens only on your own computer. To put it on a server, set a password there, set
`BIND_HOST` and `ALLOWED_HOSTS`, and put it behind a proxy that provides HTTPS: sign-in does not work
without HTTPS on other addresses. Behind a proxy, set uvicorn's `FORWARDED_ALLOW_IPS` to the proxy's
address, or the limit on wrong passwords counts all visitors as one.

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
uv run python -m research_team.evals --limit 1
```

This runs real research on the questions in `evals.json` with the model that is chosen in the app, so paid
providers charge for it. It scores topics covered, quotes that are real, quotes from pages that were read in full,
statements that passed the fact check, independent sources, time and tokens, and saves everything in
`data/evals`. The same model checks its own statements, so read some reports too.

## CI/CD

Every pull request and every push to `main` runs these checks (`.github/workflows/ci.yml`):

| Check | Fails when |
|---|---|
| Lint and format | `ruff` finds a problem, the lock file is out of date, or the JavaScript does not parse |
| Tests and coverage | A test of the server or the page fails, or coverage drops below 80% |
| Dependency audit | A dependency has a known vulnerability |
| Container starts | The image does not build, or the app in it does not answer |
| Quality gate | Any check above did not pass |

After the gate passes on `main`, the image is published to `ghcr.io/0advi/deep-research-team`. Nothing is
deployed to a server. Dependabot proposes updates weekly.

## Limits

- The free search engines are unreliable. Set `TAVILY_API_KEY` for steadier results.
- Pages that need JavaScript or a login can't be read, and neither can scanned PDFs. Many journals and
  newspapers refuse programs. Of 24 search results for four test questions, 12 could be read directly and 5
  more in an archive. What the search says about the rest can still be quoted, with a label.
- An archived copy may be old. Its day is shown with the source.
- Paper search covers abstracts, and its ranking is rough. Half of ten test papers could be read in full. OpenAlex
  allows about 100 free searches a day from one network. After that, Crossref takes over, which finds less.
- Nobody but the models' makers and a few testers has compared the models in the list. Try them out yourself.
- Runs live in one server process. Running several would need Postgres and a job queue.
