# The manual

How to run the research team, ask it something and use its reports. How it is built is in
[architecture.md](architecture.md), and how well it works in [evaluation.md](evaluation.md).

## Run it

You need [uv](https://docs.astral.sh/uv/), which brings Python along. In a copy of the project:

```bash
uv run python -m research_team
```

Without a copy, in one line. Then everything is kept in `.research-team` in your home folder:

```bash
uvx --from git+https://github.com/0Advi/deep-research-team research-team --open
```

Open http://localhost:8000 and choose a password. To change it later, or if you forget it, run
`uv run python -m research_team.password`, which also signs out every browser. Limits and other settings can be
set in a file called `.env`, for which `.env.example` is the pattern.

The app starts in **demo mode**, which needs no key: searches are real, but simple rules stand in for the
model, so reports are only copied sentences. For real reports, choose a model on the page **Models**.

## Choose a model

**On this computer.** With [Ollama](https://ollama.com/download) installed, the page lists its models, says
which others fit your memory, and downloads them. They are free, and only the searches leave the computer. They
also make more mistakes than large ones. On an M1 Mac with 8 GB of memory, `qwen3:4b` took between 63 and 125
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

## Ask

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

## Use a report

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

**What holds it up** draws a line from every statement to its sources. Take a source away, and you see which
statements fall without it and whether the short answer still stands. Then you can have the report written again
without that source.

**Watch how it was made**, below the title, plays the whole research back in about half a minute, with a slider and
other speeds. It needs no model, so it also works where none is running.

**Every step** shows on a time line who of the team was at work when, each call of a model, each search and each
page. Open a step to read the very words that went to the model and came back.

If a page tried to tell the team what to write, the box below the short answer says so and shows what it said. The
team did not get to read that ([security.md](security.md)).

**Look again** researches the same question anew, now or every day, week or month. It tells which sources are new,
which are gone, and which pages give other figures by now. That works while the app is running, and what was missed
is made up for.

When a report is done, you can ask questions about it. **Answer from this evidence** looks through everything that
the team has read for it. Mark some words in the text to ask about just those. **Start new research** plans a new
run that knows about the first.

Safari and Chrome can put the page into the Dock as an app of its own. Its icon shows how many things wait for you.

## Choose the evidence yourself

Tick **Let me choose the evidence before the report is written** when you ask, and the run also pauses
between the review and the report (`choose_evidence` in the API). It shows every finding whose quote is
real, and what the reviewer set aside and why. Leave out a finding or a whole source, take back what the
reviewer set aside, or insist on a quote that the report must cite. You can also add questions: they are
researched first, without the sources you left out completely, and then you choose again.

Your choice outranks the reviewer's, but a quote that failed the check stays out. If the writer ignores
what you insist on twice, the report says so. The downloaded report lists what you left out.

## Make a new version of a report

Under **Make a new version**, a finished, failed or stopped run can be the start of another one
(`POST /api/runs/{id}/branch` in the API). Change its list of questions, leave out sources, or change
nothing and have it written again, for example with another model. What was already found is reused, so
only new questions get a researcher. If something is gone, the reviewer looks at the rest again, but it
adds no questions of its own. If one researcher keeps failing, a version without its question still gives
you a report.

The first run stays as it is, and you can delete either one without the other. Reused quotes are not read
again, so a page may have changed since.

## Settle disagreements between sources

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

## Find documents by meaning

By default, document search only matches words, so "rent" does not find "lease". Choose a small model for it
at the end of the page **Models** to match meaning as well. The two rankings are merged, and documents you
already added are included the next time you search. `EMBED_MODEL` in `.env` does the same.

## Use it from other programs

### From AI tools, over MCP

The research team is also an MCP server. In Claude Code, for example:

```bash
claude mcp add research-team -- uv --directory "$PWD" run python -m research_team.mcp_server
```

It offers `research`, `search_documents`, `list_reports` and `read_report`. It uses the model that is chosen
in the app, so `research` costs money with a paid provider. Reports made this way go to the tool that asked and are not
listed in the web app.

### From scripts

Make a key in the settings, under **Access for other programs**. It lets a program ask the team and read its reports. It
can't delete anything or get at documents, settings, models and other keys, and you can take it back.

```bash
curl http://localhost:8000/api/runs -H "Authorization: Bearer $KEY" --json '{"question": "Do heat pumps save money in cold climates?", "auto_approve": true, "depth": "quick"}'
```

The address `/docs` lists all calls, once you are signed in.

### From agents of other makers, over A2A

With the same key, agents can give the team a task over the [A2A protocol](https://a2a-protocol.org), version 1.0.
The card at `/.well-known/agent-card.json` tells them how. A task comes back with the report in Markdown, and with
its sources and quotes as data. A further question in the same context is a follow-up.

```bash
curl http://localhost:8000/a2a -H "Authorization: Bearer $KEY" -H "A2A-Version: 1.0" --json '{"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": {"messageId": "1", "role": "ROLE_USER", "parts": [{"text": "Do heat pumps save money in cold climates?"}], "metadata": {"depth": "quick"}}}}'
```

### Send the recordings to a collector

Every step of a run is recorded in `data/traces.db`. If you name a collector with the usual variables of
[OpenTelemetry](https://opentelemetry.io), the recordings are sent there as well, by its conventions for generative
AI. That works with Jaeger, Grafana Tempo, Langfuse and others.

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 uv run python -m research_team
```

`OTEL_EXPORTER_OTLP_HEADERS` takes what the collector wants for signing in. Questions, prompts and answers stay on
your computer, unless you set `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true`.

## Show it to others

The page can also work without a server, on recordings of real research. This does the research and keeps what the
page heard of it, and then writes a folder that any web server can show:

```bash
uv run python -m research_team.showcase record "Do heat pumps save money in cold climates?"
```

```bash
uv run python -m research_team.showcase build
```

```bash
uv run python -m research_team.showcase serve
```

Quotes are part of a recording, each with its source. Whole pages are not, because they belong to others.

The [public demonstration](https://0advi.github.io/deep-research-team/) is made like this. To publish it anew, start the
workflow *Publish the demonstration* by hand on GitHub.

## In a container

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
