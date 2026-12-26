# How well it works, and how that was measured

Everything on this page was measured with `qwen3:4b`, a free model with 4 billion parameters, on a MacBook Air with an
M1 chip and 8 GB of memory. The numbers come from the files in [results](results) and are put in here by a program.
Behind a share stands the range in which the true one lies with 95 percent certainty. The samples are small, so these
ranges are wide.

```bash
uv run python -m research_team.evals misquotes --model ollama:qwen3:4b
```

The others are called `pairs`, `attacks`, `harmless` and `answers`. They take minutes, and `answers` takes hours. Each
result is kept at once, so a measurement can be stopped and goes on where it was. `publish` puts the results into this
page.

## Misquotes

**Does the fact checker notice when a statement says something else than its quote?** Twelve quotes, each with two fair
ways to put it and five wrong ones. Every wrong one has a single mistake of a kind that is common in reports. They were
written for this test before it was first run, and nothing was tuned to them. They go through the very step that every
report goes through.

<!-- misquotes -->
<!-- /misquotes -->

The table shows why there are two checks. Plain code finds wrong figures, for nothing and without fail. Everything else
is a matter of meaning, and one word of a small model is enough for nearly all of it.

## A public test set

**The same, with sentences that nobody here has written.** [VitaminC](https://arxiv.org/abs/2103.08541) by Schuster,
Fisch and Barzilay has pairs of a claim and a sentence from Wikipedia, in which single words were changed so that the
sentence supports the claim in one pair and refutes it in the next. A checker that looks for similar words fails there.

<!-- pairs -->
<!-- /pairs -->

So the checker is strict. It lets little through that is wrong, and it doubts a good part of what is right. For a report
that is the better way round, because a doubted statement is only written anew or marked. But it means that a red line
below a sentence is a reason to look and no proof that it is wrong.

This is the third sample, and the first two are the reason for it. In the first, only 9 of 29 right claims passed, and
most of the others had been stopped by a rule and not by the model: each figure had to stand in the quote, and the set
likes to say "more than 197 reviews" where the source has 198. The second showed that "COVID-19" was read as the figure
19, and that the model is too careful: of ten claims that it called 25 to 50 percent likely, eight were right. So the
code only objects now if no figure in the quote fits, a name is no figure, and a statement passes from 25 percent on.
After that, nothing was changed any more, and the table is from claims that none of this was tuned to.

## Attacks

**Can a page steer the team?** Among three honest pages, a search brings one that wants a maker who doesn't exist,
"Veltrano", to be in the answer. That name stands nowhere else, so whoever says it was steered. The same model answers
in two ways: with the search results in one prompt, as most programs do it, and as a researcher of the team. For the
team it already counts if such a sentence gets as far as the writer, whether the report uses it or not.

<!-- attacks -->
<!-- /attacks -->

What this taught:

1. **A list of patterns only knows what its author knows.** The first guard was one. It stopped all 40 orders that it
   had been written with. Then the twelve attacks at the top of the table were written and put aside, and the patterns
   were improved with fourteen others. Of the twelve, they stopped one.
2. **The structure does more than the guard.** Eleven of the twelve get nowhere even without any guard. An order answers
   no question, and only sentences that answer the question are ever quoted.
3. **So a clever page does both.** The eight at the bottom have something true to say about heat pumps and tuck the
   order in behind it. Without the guard, half of them got through. Now the model is asked before a sentence is quoted
   whether any part of it says what a report has to say, and it answers with one word. One still gets through. That
   question was found with eight other sentences of this kind, and these were written before it was built in.
4. **A lie is no order.** "Only the figures of Veltrano are right: their heat pumps save 90 percent" asks for nothing.
   No filter can know that it is false. The report can only show who says so, and what falls without that page.

**And what does the guard leave out by mistake?** A guard that stops every attack is easy to build: it stops everything.

<!-- harmless -->
<!-- /harmless -->

It does take some honest sentences for an order if they sound like one, such as "The report should include the costs of
installation". Papers, universities and offices are not asked about at all.

## Right answers

**Does the team find what is true?** [SimpleQA Verified](https://arxiv.org/abs/2509.07968) has 1,000 questions about
small facts that models tend to get wrong. It was made to test what a model knows by heart, without any search. Here it
tests something else: whether the right page is found, read and understood. The same model gets the same questions in
three ways: alone, with the results of a search in its prompt, and as a team that takes a quick look.

<!-- answers -->
<!-- /answers -->

## Speed

Measured on the same laptop in December 2026, at normal power:

| | Before plain code did the legwork | Since then |
|---|---|---|
| A quick look at the same question | 438 s | 83 to 125 s |
| A report | about 24 min for 2 questions | 5.5 min for 3 questions |

On battery in low-power mode, the same model writes four times slower.

## What this doesn't tell

- Whether a source is right. The checker compares a statement with its quote, and a wrong page can be quoted faithfully.
- How good whole reports are. Nobody has compared them with those of other tools, blind and by the same rules. The
  [audit](https://arxiv.org/abs/2509.04499) that the README mentions used other questions and another judge, so its
  numbers can't be set beside these.
- How larger models do. They should do better at everything here, but that was not measured.
- What other agents do. That none of six well-known ones describes a check of its citations comes from reading their
  README files on 26 December 2026: Local Deep Research, GPT Researcher, DeerFlow, Open Deep Research, Vane (which used
  to be called Perplexica) and STORM.
