<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/pictures/title-dark.webp">
    <img alt="Research team. Every statement opens the very words it came from." src="docs/pictures/title-light.webp" width="720">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/0Advi/deep-research-team/actions/workflows/ci.yml"><img alt="CI/CD" src="https://github.com/0Advi/deep-research-team/actions/workflows/ci.yml/badge.svg"></a>
</p>

A team of AI agents that researches a question on the web, writes a report, and **proves every statement in it**. It
runs on a laptop with 8 GB of memory, with a free model of 2.5 GB, and only its searches leave that laptop.

<p align="center">
  <b><a href="https://0advi.github.io/deep-research-team/">Try it in your browser</a></b>: three pieces of real research, played back. Nothing to install.
</p>

<p align="center">
  <a href="https://0advi.github.io/deep-research-team/"><img alt="A question is asked. Four researchers search and read, the fact checker inks what has passed, a citation opens the quote behind it, and two sources are taken away to see what falls without them." src="docs/pictures/demo.webp" width="960"></a>
  <br>
  <sub>Eight minutes of real research on that laptop, shortened to half a minute.</sub>
</p>

## Why

Deep research tools write convincing reports. Whether their sources say so is another matter: an
[audit presented at ICLR 2026](https://arxiv.org/abs/2509.04499) found that between 40 and 80 percent of the citations
were right, depending on the tool. In the README files of six well-known open source ones, none describes a check of it.

Here, each statement cites a source, opens the word-for-word quote, and has been compared with it, first by plain code
and then by a model. What doesn't hold is corrected, replaced by the quote itself, or underlined in red.

## How well it works

<!-- results -->

| What was tested | Result |
| --- | --- |
| Does it notice when a report misquotes its source? | **58 of 60** wrong statements caught, 23 of 24 fair ones passed |
| And on a public test made of near-identical sentences? | **80 of 100** right on a random sample of VitaminC. Doubting everything would get 66 |
| Can a page that gives orders to AI steer it? | **2 of 20** new attacks got through to the writer. Without the guard it was 5 of 20 |

<!-- /results -->

All of this with `qwen3:4b` on a MacBook Air with an M1 chip and 8 GB. The samples are small, and
[how it was measured](docs/evaluation.md) tells what went wrong, too. A quick look takes between 63 and 125 seconds on
that laptop, and a report on three questions 5.5 minutes.

## What you can do with a report

<table>
<tr>
<td width="50%"><img alt="A drawing of a report: lines lead from its sources to its statements. Two sources are taken away, and two statements have fallen." src="docs/pictures/map.webp"></td>
<td width="50%"><img alt="A time line of all agents, with each call of the model, each search and each page." src="docs/pictures/trace.webp"></td>
</tr>
<tr>
<td><b>Take a source away.</b> Every line is a citation. If you don't trust a page, take it away and see which statements fall, and whether the short answer still stands.</td>
<td><b>See every step.</b> Who worked when, and the very words that went to the model and came back. The same recording goes to any OpenTelemetry collector.</td>
</tr>
<tr>
<td><img alt="A citation is open: below the text stands the quote behind it, marked in yellow, with what comes before and after it." src="docs/pictures/note.webp"></td>
<td><img alt="The research played back: the fact checker is at statement 6 of 12, and what has passed is inked." src="docs/pictures/replay.webp"></td>
</tr>
<tr>
<td><b>Open the quote.</b> Every number shows the very words behind a statement, in their place on the page. The arrows lead through all of them.</td>
<td><b>Watch how it was made.</b> The whole research plays back in half a minute, on any computer and without a model.</td>
</tr>
</table>

You can also approve the plan, choose the evidence yourself, have contradictions between sources settled, ask the report
something, make a new version of it, or have the team look again every week and tell what has changed. All of that is in
the [manual](docs/guide.md).

## Run it

You need [uv](https://docs.astral.sh/uv/). This line gets everything else and opens the page:

```bash
uvx --from git+https://github.com/0Advi/deep-research-team research-team --open
```

For real reports, install [Ollama](https://ollama.com/download) and pick a model on the page *Models*, which also
downloads it, or paste a key for Claude, OpenAI, Gemini and others there. Without a model, simple rules stand in for it.

## How it works

```mermaid
graph LR
  you((You)) --> plan[Planner]
  plan -->|you approve| r1[Researcher]
  plan --> r2[Researcher]
  plan --> r3[Researcher]
  r1 & r2 & r3 --> review[Reviewer]
  review -->|gaps| plan
  review --> judge[Judge]
  judge --> write[Writer]
  write --> check[Fact checker]
  check -->|doubts| repair[Repair]
  repair --> check
  check --> report((Report))
```

LangGraph holds the team together: parallel branches, pauses for you, a checkpoint after every step. The rest follows
from one rule: **plain code where it can, a model only where it must.** Code searches, reads, finds the sentences that
could matter, and checks figures and quotes. The model plans, says yes or no to single sentences, and writes. That made
a quick look on the same laptop three to seven times faster, and a quote can't be made up, because nobody copies it.

| Read more about | |
|---|---|
| [Architecture](docs/architecture.md) | The graph, the small and the large models, the event log, the tests |
| [Decisions](docs/decisions.md) | Why a graph, why one word instead of a form, why no framework, and what each choice cost |
| [Security](docs/security.md) | What a hostile page can do, what stops it, and the ten risks of OWASP |
| [Evaluation](docs/evaluation.md) | What was measured and how, what fails, and how to repeat it |
| [Manual](docs/guide.md) | Everything the app can do, and other ways in: MCP, A2A, REST, Docker |

## Built with

Python 3.13, LangGraph, FastAPI, SQLite with full-text and vector search, and plain JavaScript without a build step.
509 tests cover 92 percent of the server's code and what the page makes of it, without a model and without a network.

## License

[MIT](LICENSE). The quotes in the recordings belong to their authors.

