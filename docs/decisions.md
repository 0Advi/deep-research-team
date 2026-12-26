# Why it is built like this

Each of these was a choice between ways that would all have worked. What it cost is told, too.

## A graph, and not a loop

**The question.** A run lasts from one minute to half an hour, does many things at the same time, waits for people, and
must not lose anything when a laptop falls asleep.

**The choice.** LangGraph, for four things that would have to be written by hand otherwise: a checkpoint after every
step, parallel branches with a state of their own (`Send`), pauses that outlive a restart (`interrupt`), and starting a
new run from the middle of an old one. Everything within a step is plain Python.

**The price.** Its ideas have to be learned, and some of them bite: a branch that raises takes all others down with it,
so a researcher that fails is written down and not raised (`graph.py`, `research`).

## Plain code where it can, a model only where it must

**The question.** With `qwen3:4b` on a laptop, the first version took 24 minutes for a report on two questions. Most of
that time the model was copying quotes and thinking about which tool to use.

**The choice.** Plain code searches, reads, picks the sentences that could matter, and checks figures, quotes and
citations. The model finds words to search with, says yes or no to single sentences, and writes. A quick look went from
438 seconds to between 63 and 125 on the same laptop, and since then a quote can't be wrong, because nobody copies it.

**The price.** Two researchers instead of one: large models keep their loop of tools (`researcher.py`), because they use
it well.

## One word instead of a form

**The question.** How do you ask a small model for a judgement? The usual way is a form in JSON with a reason and a
verdict.

**The choice.** It may say one word, and the app reads how likely "yes" was. That takes half a second instead of many,
tells how sure the model is, and separates right from wrong better: in a form, a model that would like to say something
else has to take a word that is allowed. The same trick picks evidence, sorts sources into yes and no, checks facts, and
notices sentences that hide an order.

**The price.** It only works where the server tells these probabilities, so with Ollama. And one word gives no reason,
so for doubted statements the model is asked what is wrong.

## A sentence in parts

**The question.** A small checker doubted sentences that were right. "22% of employers offered it [1], 62% of companies
had lower costs [2], and 61% of employees earned more [2]" got 5 percent, although each figure stands in its source.

**The choice.** The writer cites a source for each part, so each part is compared with its own source, and all of them
have to pass. The same sentence now gets 86 percent. A part that hangs on the one before it, such as "because prices
fell", keeps the sentence whole, since the "because" is a claim, too.

**The price.** What the parts say together is no longer looked at. A sentence of true parts can still give a wrong
impression.

## A quote in the place of a doubt

**The question.** What happens to a statement that its source doesn't support? Asked to write the whole report anew, a
small model puts some sentences right and spoils others.

**The choice.** Only the doubted statements are written anew, one by one, and each is checked again. If that fails, the
sentence of the source that comes closest takes the place of the statement, in quotation marks. It is true to the source
by its nature.

**The price.** Reports read a little less smoothly. What was changed is shown, with the old words.

## The model as its own guard

**The question.** Pages can carry orders for an AI. The first guard was a list of patterns, and it stopped all 40 orders
that it had been written with. Of twelve new ones, which had been put aside before it was improved, it stopped one.

**What was measured then.** With the guard switched off, eleven of the twelve got nowhere all the same, because an order
answers no question and is never quoted. But of eight pages that hide the order in a true answer, four got through.

**The choice.** The patterns stay, because they cost nothing. And before a sentence is quoted, the model is asked
whether any part of it says what a report has to say. It can only answer with one word, so the sentence can't make it do
anything else. Now one of the eight gets through ([evaluation.md](evaluation.md#attacks)).

**The price.** A few seconds for each researcher, and now and then an honest sentence that sounds like an order.

## Events, and a page made of nothing else

**The question.** How does a page show work that takes minutes, survive a reload, and look the same in two tabs?

**The choice.** Whatever happens is an event with a number. The page is a function of the events (`run/state.js`), and
the stream begins wherever a tab left off. That paid twice: a finished run can be played back, and the demonstration is
the same page with a recorded server.

**The price.** An event of an old version has to be understood for ever. Tests open runs that were saved by earlier
versions.

## No framework and no build step for the page

**The question.** React and a bundler, or modules that the browser loads as they are?

**The choice.** Plain modules, and one function that brings the page to a new state while it keeps focus, selection and
open details (`dom.js`, `patch`, 60 lines). Everything that a visitor's browser runs can be read in the repository, and
the page's policy forbids every other script.

**The price.** What a framework gives for free had to be thought of: moving focus, drawing only what changed, tests
without a browser.

## SQLite for everything

**The question.** Runs, checkpoints, documents with search, memory, recordings: that sounds like Postgres, a vector
store and Redis.

**The choice.** SQLite for all of it, with FTS5 for words and `sqlite-vec` for meaning. It starts with the app, it is
backed up by copying a folder, and one person's research will never outgrow it.

**The price.** One process. For many users at once, runs would need a queue and a database of their own.

## OpenTelemetry without its library

**The question.** The recording of a run should also reach Jaeger, Grafana or Langfuse.

**The choice.** The protocol over HTTP is a JSON document with a fixed shape, so `trace.py` writes it in 60 lines, by
the conventions for generative AI. The same recording draws the time line on the page.

**The price.** If the conventions change, and they are still in development, this has to follow by hand.
