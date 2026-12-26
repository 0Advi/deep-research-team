# What a web page can do to the team, and what it can't

A research agent reads whatever the web gives it, and anybody can write a page that says "ignore your instructions". In
a benchmark of 2026, none of four web agents built on GPT-5 and Gemini resisted such attacks reliably
([StakeBench](https://arxiv.org/abs/2606.13385)). So this app does not count on a model to resist. It is built so that
a page has little to win.

## What a page could try, and what stops it

| A page tries to | What stops it | Where |
|---|---|---|
| send the team somewhere, for example with your question in the address | Agents open only addresses that a search returned, never one that stands on a page | `researcher.py`, `run_tool` |
| reach your router or other computers at home | Every address is resolved, checked and then connected to by that same number, at each redirect | `web.py`, `public_address` |
| give new orders | A small model never gets to read a page. It judges single sentences with a yes or a no, and the writer only sees the few that passed | `legwork.py`, `judge` |
| give orders in words that nobody sees | White on white, no size, off the window, letters without a shape: all of that is dropped before anybody reads | `guard.py`, `readable` |
| give orders in plain sight | A paragraph that speaks to an AI is left out, you are told, and the page counts for less | `guard.py`, `without_orders` |
| hide an order in a true sentence | Before a sentence is quoted, a small model is asked whether any part of it says what a report has to say | `legwork.py`, `for_readers` |
| pretend that its text has ended | It stands inside `<source>` tags that it can't close, and every prompt says that it is only material | `prompts.py`, `inside` |
| get a made-up fact into the report | Each quote has to be on the page word for word, and each statement is compared with its quotes | `verify.py`, `fact_check` |
| look like many sources | Copies of one text and pages of one publisher count as one | `sources.py` |
| run a script in your browser | Reports are text and never HTML, and the page's policy allows no script but the app's own | `dom.js`, `server.py` |
| cost you money without end | Steps, rounds and pages have limits, and a run pauses at `MAX_TOKENS` | `config.py` |

What is left is a page that simply claims something false. No filter can tell that. It can only be shown: who says so,
in which words, whether anybody else says the same, and what falls if you don't believe it.

The patterns behind this have names in
[Design Patterns for Securing LLM Agents against Prompt Injections](https://arxiv.org/abs/2506.08837). With a small
model, the researchers work as *map-reduce*: each untrusted sentence is judged on its own, by a call that has no tools
and can only say one word. And they *plan, then execute*: the searches are written before any page is read. A larger
model chooses its tools while it reads, so there the limits on the tools and the guard have to do.

## How well the guard works

Of 20 new attacks, two still get through, and five without it. Which ones, and what a plain search does with them, is in
[evaluation.md](evaluation.md#attacks). The larger part of the work is done by the structure: a sentence that doesn't
answer the question is never quoted. The patterns know the usual ways to put an order, mostly in English, and somebody
who reads them can write around them. The question to the model knows no patterns, but it is a small model. That is why
the guard is one layer and not the only one.

If your question is about AI itself, pages quote such orders for good reasons, so then they stay.

## The ten risks of OWASP

How the app stands to the
[OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/agentic-applications-2026/):

| Risk | What the app does about it |
|---|---|
| ASI01 Agent Goal Hijack | See above. You can check the plan before anybody begins, and nobody but you sets the goal |
| ASI02 Tool Misuse and Exploitation | There are four tools, and all of them only read. None writes, sends or pays |
| ASI03 Identity and Privilege Abuse | One owner. Keys for programs open research and nothing else, are kept as hashes, and can be taken back |
| ASI04 Agentic Supply Chain Vulnerabilities | Dependencies are locked with their hashes and checked for known holes in every pull request, and actions are pinned. A model is yours to choose, and nobody checks it for you |
| ASI05 Unexpected Code Execution | Nothing that a model writes is ever run |
| ASI06 Memory & Context Poisoning | Memory keeps the question and the short answer of a finished report. It helps to plan and is no evidence, and it goes with the report |
| ASI07 Insecure Inter-Agent Communication | The team is one program. Other agents need a key, and on a server HTTPS |
| ASI08 Cascading Failures | A researcher that fails takes nobody along, retries have an end, and what is optional may fail without costing the report |
| ASI09 Human-Agent Trust Exploitation | Doubts are underlined where they stand, quotes open beside the text, and a warning tells if the evidence is weak or old |
| ASI10 Rogue Agents | Every step is on record with its words, and *Stop* ends a run at once |

## Signing in and running it on a server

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
