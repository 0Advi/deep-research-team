import asyncio
import json
import math
import socket

import httpx
import pytest
from langchain_core.messages import AIMessage
from ollama import AsyncClient

from research_team import web
from research_team.errors import ModelCutOffError, explain, is_transient
from research_team.library import Library, relevant_parts
from research_team.llm import ChatLLM, Model, bounded, chances
from research_team.papers import from_crossref
from research_team.schemas import Corrections, Extraction, FactCheck, Outlook, Ruling
from research_team.verify import (
    by_sentence,
    citation_problems,
    cite_quotes,
    cited_statements,
    is_copy,
    number_sources,
    parts_of,
    quote_in_text,
    quote_instead,
    ranges_spelled_out,
    replace_statement,
    strip_unknown_citations,
    tidy_findings,
    unsupported_numbers,
    without_citations,
    without_end,
)

TEXT = 'The study, run in 2023, found "savings of 24 percent" across 77 homes in Norway.'


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("found savings of 24 percent across 77 homes", True),  # punctuation differs
        ("The study run in 2023 found savings of 24 percent across 77 homes in Norwai", True),
        ("The study in 2023 found savings of 24 percent across 77 homes in Norway", True),
        ("The study run in 2023 found savings of 24 percent across 77 houses in Norway", False),
        ("The study run in 2023 found savings of 42 percent across 77 homes in Norway", False),
        ("Heat pumps always pay for themselves within two years", False),
        ("24 percent", False),  # too short to prove anything
    ],
)
def test_quote_must_be_in_source(quote, expected):
    assert quote_in_text(quote, TEXT) is expected


QWEN = Model("ollama", "qwen3:4b", small=True, parallel=1, thinks=True)


def test_citations():
    finding = {"id": "1-1", "url": "u1", "title": "T", "claim": "c", "quote": "q"}
    assert [s["n"] for s in number_sources([finding, finding, finding | {"url": "u2"}])] == [1, 2]
    assert citation_problems("Fine [1, 2].", 2) == []
    assert citation_problems("Bad [3] and [1].", 2) == ["These citations point to no source: [3]"]
    assert citation_problems("None.", 2) == ["The report cites no sources"]
    long, named = "word " * 60, 'The paragraph that starts with "word word word word word word" has'
    for draft in (f"Ok [1].\n\n{long}", f"## Short answer  \n{long}\n\n## More\nOk [1]."):
        assert citation_problems(draft, 2) == [f"{named} no citation"]
    assert citation_problems(f"Ok [1].\n\n## Open questions\n{long}", 2) == []
    assert strip_unknown_citations("A [1, 9] b [9].", 2) == "A [1] b."


def test_library_search_and_delete(tmp_path):
    library = Library(tmp_path / "l.db")
    doc = library.add("notes.txt", b"Our Bergen office pays 1.20 kroner for each unit of power.")
    library.add("other.txt", b"Lunch is served at noon in the canteen.")
    [hit] = library.search('What does the "Bergen" office pay? NEAR(x) *')
    assert hit["title"] == "notes.txt, part 1"
    library.delete(doc["id"])
    assert library.search("Bergen") == []
    with pytest.raises(ValueError, match="not a PDF"):
        library.add("x.bin", b"\xff\xfe\x00")
    with pytest.raises(ValueError, match="No text"):
        library.add("empty.txt", b"  ")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost:8000/api/runs",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://0.0.0.0/",
        "http://2130706433/",
        "file:///etc/passwd",
    ],
)
async def test_reader_refuses_private_addresses(url):
    with pytest.raises(web.FetchError, match="public internet|Only http|Could not"):
        await web.fetch_page(url)


async def test_reader_checks_every_redirect(monkeypatch):
    """A public page must not be able to bounce the reader to a private one."""
    asked = []

    async def address(host, port):
        asked.append(host)
        return "93.184.216.34" if host == "example.com" else await real(host, port)

    real = web.public_address
    monkeypatch.setattr(web, "public_address", address)

    def respond(request):
        assert request.url.host == "93.184.216.34"  # connects to the address it checked
        assert request.headers["host"] == "example.com"
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        web.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(respond))
    )
    with pytest.raises(web.FetchError, match="public internet"):
        await web.fetch_page("http://example.com/")
    assert asked == ["example.com", "127.0.0.1"]


async def test_mixed_dns_answers_are_refused(monkeypatch):
    import asyncio

    async def getaddrinfo(*_, **__):
        kind = (socket.AF_INET, socket.SOCK_STREAM, 6, "")
        return [(*kind, ("93.184.216.34", 80)), (*kind, ("192.168.1.1", 80))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo, raising=False)
    with pytest.raises(web.FetchError):
        await web.public_address("sneaky.example", 80)


async def test_flaky_search_is_retried(monkeypatch):
    answers, engines = [web.DDGSException("No results found."), None], []

    class FakeSearch:
        def __init__(self, timeout):
            pass

        def text(self, query, max_results, backend):
            engines.append(backend)
            if error := answers.pop(0):
                raise error
            useless = [
                {"href": "https://www.bing.com/aclick?ld=1", "title": "Buy pumps", "body": "Ad"},
                {"href": "/go/v1/AfP_DAcz8oQnazAAZAF", "title": "A redirect", "body": "b"},
            ]
            page = {"href": "https://example.com", "title": "Long " * 60, "body": "b"}
            return useless if query == "only useless" else [*useless, page]

    async def no_wait(_):
        pass

    monkeypatch.setattr(web, "DDGS", FakeSearch)
    monkeypatch.setattr(web.asyncio, "sleep", no_wait)
    [result] = await web.search_web("q")  # without the advertisement and what leads nowhere
    assert answers == [] and len(result["title"]) <= 110
    assert engines == ["yahoo", "auto"]  # first the one that answers most reliably
    answers += [None] * 3
    with pytest.raises(web.FetchError, match="nothing"):  # the other engines were asked, too
        await web.search_web("only useless")
    assert answers == []


async def test_searches_keep_their_distance(monkeypatch):
    waits = []

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(web, "_free_from", 0.0)
    monkeypatch.setattr(web.asyncio, "sleep", wait)
    for _ in range(3):
        await web._in_turn()
    assert waits == pytest.approx([0, web.APART, 2 * web.APART], abs=0.1)


@pytest.mark.parametrize(
    ("body", "text", "date"),
    [
        ("Jul 8, 2026 · Pumps save money.", "Pumps save money.", "2026-07-08"),
        ("Pumps save money since Jul 8, 2026.", "Pumps save money since Jul 8, 2026.", ""),
    ],
)
def test_the_date_in_front_of_a_search_result_is_no_part_of_it(body, text, date):
    found = web.found_on_web({"href": "https://a.example", "title": "T", "body": body})
    assert (found["text"], found["date"]) == (text, date)
    recent = web.found_on_web({"href": "https://a.example", "title": "T", "body": "2 days ago · A"})
    assert recent["text"] == "A" and recent["date"] >= "2026-12"


def test_a_search_result_only_says_what_its_own_page_says():
    def result(name, inside=""):  # as in Yahoo's page, where a result can hold those after it
        title = f"<a href='https://r.example/RU=https%3a%2f%2f{name}.example%2f/RK=2'>On {name}</a>"
        text = f"<div class='compText'><p>The <b>{name}</b> text.</p></div>"
        head = f"<div class='compTitle'><h3>{title}</h3></div>"
        return f"<li><div class='algo relsrch'>{head}{text}{inside}</div>"

    engine = web.Yahoo()
    page = f"<ol>{result('first')}{result('rich', inside=result('third') + result('last'))}</ol>"
    results = engine.post_extract_results(engine.extract_results(page))
    assert [(r.href, r.title, r.body) for r in results] == [
        (f"https://{name}.example/", f"On {name}", f"The {name} text.")
        for name in ("first", "rich", "third", "last")
    ]


def test_ollama_keeps_thoughts_out_of_free_text():
    # With thinking off, qwen3 writes its thoughts into the answer itself.
    llm = ChatLLM(QWEN)
    assert llm.model.reasoning is False
    assert llm.free_model.reasoning is True


class Thinkers:
    """A local model with and without thinking. `asked` tells which of the two had to answer."""

    def __init__(self, ends="stop", **answer):
        self.llm, self.asked, self.messages = ChatLLM(QWEN), [], []

        class Model:
            def __init__(self, thinks):
                self.thinks = thinks

            def with_structured_output(self, form, **_):
                self.form = form
                return self

            async def ainvoke(model, messages):
                self.asked.append((model.form["title"], model.thinks))
                self.messages.append(messages)
                why = {"done_reason": ends if model.thinks else "stop"}
                raw = AIMessage(json.dumps(answer), response_metadata=why)
                return {"raw": raw, "parsed": answer}

        self.llm.model, self.llm.free_model = Model(False), Model(True)


@pytest.mark.parametrize(
    ("schema", "answer", "thinks", "finished"),
    [
        (Ruling, {"verdict": "both", "reason": "Different homes."}, True, False),
        (FactCheck, {"checks": []}, False, False),  # it judges while it writes down the reasons
        (Corrections, {"corrections": []}, False, True),
    ],
)
async def test_a_local_model_thinks_before_it_rules_and_only_then(schema, answer, thinks, finished):
    local = Thinkers(**answer)
    assert await local.llm.decide(schema, "s", "u", {}) == answer
    assert local.asked == [(schema.__name__, thinks)]
    [messages] = local.messages
    assert isinstance(messages[-1], AIMessage) == finished
    assert ("on one line" in messages[0].text) == finished


async def test_a_text_that_is_cut_at_its_limit_ends_like_a_text():
    long = "The evidence is good for homes in the north. " * 20
    endless = ("What " + "of it " * 40)[:170]
    local = Thinkers(assessment=long[:320], gaps=[{"question": endless, "why": "x"}])
    said = await local.llm.decide(Outlook, "", "", {})
    assert said["assessment"].endswith("in the north.") and len(said["assessment"]) < 320
    assert said["gaps"][0]["question"].endswith("of…")
    form = bounded(Outlook.model_json_schema())
    assert form["properties"]["assessment"]["maxLength"] == 320
    question = form["$defs"]["PlannedQuestion"]["properties"]["question"]
    assert question["maxLength"] == 170
    verdict = bounded(FactCheck.model_json_schema())["$defs"]["StatementCheck"]["properties"]
    assert "maxLength" not in verdict["verdict"] and "maxLength" in verdict["reason"]


async def test_a_ruling_that_gets_lost_in_thought_is_asked_for_again():
    local = Thinkers(ends="length", verdict="both", reason="Different homes.")
    ruling = await local.llm.decide(Ruling, "", "", {})
    assert ruling == {"verdict": "both", "reason": "Different homes."}
    assert local.asked == [("Ruling", True), ("Ruling", False)]


# What qwen3:4b really wrote when it was asked for one or two short sentences.
CENSUS = (
    "The second source (Census 2021 results published 2022) is newer (2022 vs 2009), represents "
    "original official data (census) rather than a retelling or advertising (traveler's guide), "
    "and provides a more precise figure (1,612,000) than the older estimate (1.2 million)."
)
RAMBLING = (
    f"{CENSUS} The instructions prioritize newer figures and sources with nothing to sell over "
    "advertising, making the second side better supported."
)
NO_END = "Yes. " + "and so on " * 50


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("Different homes.", "Different homes."),
        (RAMBLING, CENSUS),
        ("東京の調査が新しい。" * 50, "東京の調査が新しい。" * 40),
        (NO_END, NO_END[:399] + "…"),
    ],
)
def test_long_comments_are_cut_after_a_sentence(written, shown):
    assert Ruling(verdict="both", reason=written).reason == shown


SOURCES = [
    {"n": 1, "evidence": [{"claim": "", "quote": "Ducted systems cost $12,000–$24,000."}]},
    {"n": 2, "evidence": [{"claim": "", "quote": "Savings were 24.0 percent."}]},
]


def test_cited_statements_are_split_and_figures_checked():
    draft = (
        "## Costs in 2026 [9]\n\nDucted costs $12,000 to $28,000 [1]. No source here.\n\n"
        "- Savings reach 24% [2]\n- In 2026 homes saved 24 percent. [2] Prices vary [1]."
    )
    found = cited_statements(draft)
    assert [(s["text"], s["cited"]) for s in found] == [
        ("Ducted costs $12,000 to $28,000.", [1]),
        ("Savings reach 24%", [2]),
        ("In 2026 homes saved 24 percent.", [2]),
        ("Prices vary.", [1]),
    ]
    reasons = [unsupported_numbers(s, SOURCES, "Costs in 2026?") for s in found]
    assert "28000" in reasons[0] and reasons[1:] == [None, None, None]


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("Source 1 found that homes saved 24 percent.", None),
        ("Homes saved 24 percent, and sources 1 and 2 agree.", None),
        ("According to source 1, 31 percent of the homes saved money.", "31"),
        ("Of the sources 31 percent agree.", "31"),
    ],
)
def test_the_number_of_a_source_is_no_figure_to_check(text, missing):
    reason = unsupported_numbers({"text": text, "cited": [2]}, SOURCES)
    assert reason == (missing and f"The cited quotes do not contain this figure: {missing}")


def test_a_copy_of_a_quote_needs_no_judge():
    quote = "We followed 77 homes. Homes with gas saved nothing, and one in five paid more."
    assert is_copy("Homes with gas saved nothing, and one in five paid more.", quote)
    assert is_copy(
        "homes with gas saved nothing and one in 5 paid more", quote.replace("five", "5")
    )
    assert not is_copy("Homes with gas saved nothing, and one in five paid.", quote)
    assert not is_copy("Homes with gas saved nothing.", quote)  # only a part of it
    assert not is_copy("Homes with gas saved nothing, and one in six paid more.", quote)
    # A word that turns the sentence around must not get lost.
    assert not is_copy("All homes saved money in the last cold winter.", f"Not all{ALL[3:]}")
    assert not is_copy(ALL, f"The maker claims that a{ALL[1:]}") and is_copy(ALL, ALL)


ALL = "All homes saved money in the last cold winter."


@pytest.mark.parametrize(
    ("statement", "quote"),
    [
        ("Homes with gas heating cut their bills by a quarter.", 1),
        ("One in three homes with natural gas paid more.", 1),
        ("The companies went back to five days after the trial.", None),
        ("Yes, homes with gas saved nothing.", None),  # an answer can't be quoted
    ],
)
def test_the_closest_quote_takes_the_place_of_a_doubted_statement(statement, quote):
    quotes = [
        "Homes with electric radiators cut their bills by 24 percent. It was a cold winter there.",
        "Homes that had used gas for heating did not cut their bills, and one in five paid more.",
    ]
    put = quote_instead(statement, quotes, f"Something else. {statement}")
    assert put == (quote and f"“{quotes[quote].rstrip('.')}”")
    # If the report says that already, it need not say it twice.
    assert quote_instead(statement, quotes, f"{' '.join(quotes)} {statement}") is None


def test_missing_figures_are_named_from_small_to_large():
    reason = unsupported_numbers({"text": "From 7.5 to 15, or 101", "cited": [2]}, SOURCES)
    assert reason == "The cited quotes do not contain these figures: 7.5, 15 and 101"


def test_repeated_quotes_are_dropped_and_findings_capped():
    def finding(quote, source="E1"):
        return {"quote": quote, "source": source, "claim": f"{source} says {quote}"}

    long = finding("in very cold zones with cheap gas it often does not")
    part = finding("cheap gas it often does not")
    other = finding("cheap gas it often does not", "E2")
    assert tidy_findings([long, part, other], 6) == [long, other]
    assert tidy_findings([finding(f"fact number {n}") for n in range(9)], 6)[-1]["quote"][-1] == "5"


def test_a_list_of_findings_has_a_limit_but_a_longer_one_is_still_valid():
    one = {"claim": "c", "quote": "q", "source": "E1", "confidence": "high"}
    assert Extraction.model_json_schema()["properties"]["findings"]["maxItems"] == 8
    assert len(Extraction(findings=[one] * 9).findings) == 9


@pytest.mark.parametrize(
    ("statement", "fine"),
    [
        ("It has more than 190 reviews.", True),
        ("It has over 200 reviews.", False),
        ("It has fewer than 250 reviews.", True),
        ("It opened before 1988.", True),
        ("It opened after 1988.", False),
        ("It cost less than $4.5 million.", False),
        ("About 200 people wrote reviews.", True),
        ("Nearly 300 people wrote reviews.", False),
        ("It has 200 reviews.", False),
        ("It may last up to 1,980 days.", False),
    ],
)
def test_a_figure_may_bound_or_round_one_that_the_quote_gives(statement, fine):
    """Whether that is the right one is then up to the model."""
    source = {"n": 1, "evidence": [{"quote": "It opened in 1962 and has 198 reviews."}]}
    objection = unsupported_numbers({"text": statement, "cited": [1]}, [source])
    assert (objection is None) == fine


def test_the_figure_in_a_name_is_no_figure():
    source = {"n": 1, "evidence": [{"quote": "The virus reached 4321 people by mid-2020."}]}

    def objection(text):
        return unsupported_numbers({"text": text, "cited": [1]}, [source])

    assert objection("COVID-19 reached 4,321 people by 2020.") is None
    assert objection("Omega-3, B12 and CO2 were not looked at.") is None
    assert "2021" in objection("It reached 4321 people by mid-2021.")
    assert "19" in objection("It reached 19 people.")


def test_a_range_of_citations_names_each_of_them():
    assert ranges_spelled_out("It works [1-3]. So [2] and [4 – 5].") == (
        "It works [1, 2, 3]. So [2] and [4, 5]."
    )
    others = "In winter [2019-2020] and [7-3] and [1-40]"
    assert ranges_spelled_out(others) == others


def test_quotes_that_were_given_the_same_claim_speak_for_themselves():
    said = [("Burnout fell from 70% to 36%", "It works"), ("Sales rose by 8%", "It works")]
    said.append(("61 companies took part in the trial", "The trial was large"))
    findings = [{"quote": quote, "source": "E1", "claim": claim} for quote, claim in said]
    claims = [f["claim"] for f in tidy_findings(findings, 6)]
    assert claims == ["Burnout fell from 70% to 36%", "Sales rose by 8%", "The trial was large"]


def fake_ollama(*replies):
    """A local model that gives these replies, and a list of the requests it gets. Each reply has
    parts, with why it ended in the last one."""
    llm, asked, replies = ChatLLM(QWEN), [], [*replies]

    def answer(request):
        asked.append(json.loads(request.content))
        *parts, ends = replies.pop(0)
        lines = [{"message": {"role": "assistant", "content": "", **part}} for part in parts]
        lines.append({"message": {"role": "assistant", "content": ""}, "done": True})
        lines[-1]["done_reason"] = ends
        return httpx.Response(200, text="\n".join(map(json.dumps, lines)))

    llm.free_model._async_client = AsyncClient(transport=httpx.MockTransport(answer))
    return llm, asked


THOUGHTS = {"thinking": "Hmm. " * 2000}


@pytest.mark.parametrize("so_far", [[], ["The answ"]])
async def test_a_local_model_that_is_lost_in_thought_has_to_write(so_far):
    llm, asked = fake_ollama(
        [THOUGHTS, *({"content": text} for text in so_far), "length"],
        [{"content": "The answer "}, {"content": "[1]."}, "stop"],
    )
    # None: forget what came before
    assert [t async for t in llm.write("s", "u", {})] == [*so_far, None, "The answer ", "[1]."]
    first, second = (body["messages"] for body in asked)
    assert [m["role"] for m in first] == ["system", "user", "assistant"] and second[:2] == first[:2]
    # At first it goes on behind a finished thought, so that it writes at once. If it thinks all the
    # same, it goes on behind its own thoughts.
    assert "I will now write" in first[2]["thinking"] and not first[2].get("content")
    assert not second[2].get("content") and len(second) == 3
    assert 0 < len(second[2]["thinking"]) < 10_000 and second[2]["thinking"].endswith("Hmm. ")
    assert all(body["think"] for body in asked)


async def test_thoughts_that_get_into_the_text_are_taken_back():
    """As in a real answer of qwen3:4b, which went on thinking aloud and then ended its thoughts."""
    said = ["The user asks about pumps. ", "I say so.\n</think>\n\nThey ", "save money [1]."]
    llm, asked = fake_ollama([*({"content": text} for text in said), "stop"])
    parts = [part async for part in llm.write("s", "u", {"follow_up": "Do they?"})]
    after = parts[parts.index(None) + 1 :]
    assert "".join(after) == "They save money [1]."
    # For an answer it goes on behind another finished thought than for a report.
    assert "answer it in a few plain sentences" in asked[0]["messages"][2]["thinking"]


async def test_a_text_that_goes_round_in_circles_is_cut():
    start = "Pumps save money [1]. " + "It depends on the price of gas, and that differs. " * 3
    again = "They work in cold places, too, as many tests by several institutes have shown [2]. "
    llm, _ = fake_ollama([{"content": start}, *[{"content": again}] * 40, "length"])
    parts = [part async for part in llm.write("s", "u", {})]
    assert None in parts and len(parts) < 15  # it was not listened to until the end
    text = parts[-1]
    assert text.startswith("Pumps save money [1].") and text.count("They work in cold places") == 1
    assert text.rstrip().endswith("[2].")


@pytest.mark.parametrize("replies", [[[THOUGHTS, "length"]] * 2, [[{"content": "a"}, "length"]]])
async def test_a_text_without_an_end_is_an_error(replies):
    llm, asked = fake_ollama(*replies)
    with pytest.raises(ModelCutOffError):
        [_ async for _ in llm.write("s", "u", {})]
    assert len(asked) == len(replies)


@pytest.mark.parametrize("negated", ["do not", "don't", "don’t", "never"])
def test_a_quote_may_not_drop_a_negation(negated):
    source = f"Tests show that heat pumps {negated} save money in very cold and windy places today."
    assert quote_in_text(source, source)
    assert not quote_in_text(
        "Tests show that heat pumps do save money in very cold and windy places today", source
    )
    assert not quote_in_text(
        "Tests show that heat pumps save money in very cold and windy places today", source
    )


def test_languages_without_spaces(tmp_path):
    assert quote_in_text("東京は日本の首都です", "ご存知の通り、東京は日本の首都です。")
    assert not quote_in_text("京都は日本の首都です", "ご存知の通り、東京は日本の首都です。")
    assert (
        Library(tmp_path / "l.db").add("a.txt", ("東京は日本の首都です。" * 200).encode())["parts"]
        > 3
    )


def test_long_pages_are_cut_to_the_relevant_parts():
    filler = [f"Paragraph {n} is about the weather and other small talk. " * 9 for n in range(30)]
    answer = "The measured savings on electricity were 24 percent over the winter. " * 6
    page = "\n".join(["An introduction to the page. " * 15, *filler, answer, *filler])
    short = relevant_parts(page, "How large were the savings on electricity?", 3000)
    assert len(short) <= 3000 and short.startswith("An introduction") and "24 percent" in short
    assert "left out here" in short
    assert relevant_parts("Short page", "Anything?", 3000) == "Short page"


def test_a_page_in_another_script_takes_no_more_room_in_the_model():
    filler = "यह पंक्ति मौसम और दूसरी छोटी बातों के बारे में है। " * 90
    page = f"{filler}\nएक सर्दी में बिजली की बचत 24 प्रतिशत मापी गई।\n{filler}"
    short = relevant_parts(page, "बिजली की बचत कितनी मापी गई?", 3000)
    assert 2000 < len(short.encode()) <= 3000 and "24" in short


def test_the_same_file_is_added_once(tmp_path):
    library = Library(tmp_path / "l.db")
    first = library.add("a.txt", b"Some useful words here")
    assert library.add("b.txt", b"Some useful words here") == first and len(library.all()) == 1


class FakeEmbedder:
    """Places texts by topic, so that rent and lease are neighbours."""

    model, broken = "fake", False
    topics = (("rent", "lease"), ("banana", "fruit"))

    def embed_query(self, text):
        if self.broken:
            raise ConnectionError("no model")
        return [float(any(w in text.lower() for w in topic)) + 0.01 for topic in self.topics]

    def embed_documents(self, texts):
        return [self.embed_query(t) for t in texts]


def test_documents_are_found_by_meaning(tmp_path):
    path, embedder = tmp_path / "l.db", FakeEmbedder()
    old = Library(path).add("office.txt", b"The lease costs 4000 euros every month.")
    library = Library(path, embedder)  # the model was chosen after the file was added
    library.add("food.txt", b"A banana is yellow and sweet.")
    assert Library(path).search("How much rent do we pay?") == []
    assert library.search("How much rent do we pay?")[0]["title"].startswith("office.txt")

    embedder.broken = True
    assert library.search("lease")[0]["title"].startswith("office.txt")  # words still work
    assert library.add("more.txt", b"More words to find")["parts"] == 1
    embedder.broken = False
    library.delete(old["id"])
    assert all("office" not in r["title"] for r in library.search("rent"))


def test_paper_records_become_plain_text():
    record = {
        "DOI": "10.1/x",
        "title": ["Heat &amp; cold"],
        "abstract": "<jats:p>Savings were <jats:italic>24</jats:italic> percent.</jats:p>",
        "issued": {"date-parts": [[2025, 6]]},
        "container-title": ["Energy"],
        "author": [{"family": "Meyer", "given": "Anna"}],
    }
    assert from_crossref(record) == {
        "url": "https://doi.org/10.1/x",
        "title": "Heat & cold (Energy, 2025)",
        "text": "Savings were 24 percent.",
        "date": "2025",
        "authors": "Meyer, Anna",
        "study": "research paper",
        "worth": 1.0,
    }
    undated = from_crossref(record | {"issued": {"date-parts": [[None]]}})
    assert undated["title"].endswith("(Energy)")


def provider_error(name, status=None):
    """An error as today's packages raise it: a class of their own below a known one."""
    parent = type(name, (Exception,), {"status_code": status})
    return type(f"Acme{name}", (parent,), {})("Something went wrong")


@pytest.mark.parametrize(
    ("error", "again", "says"),
    [
        (provider_error("APIConnectionError"), True, "Could not reach the model"),
        (httpx.ReadTimeout("slow"), True, "Could not reach the model"),
        (provider_error("RateLimitError", 429), True, "limit"),
        (provider_error("AuthenticationError", 401), False, "key"),
        (provider_error("NotFoundError", 404), False, "does not have this model"),
        (provider_error("ModelRefusalError"), False, "declined"),
        (provider_error("ContextOverflowError", 400), False, "too long"),
    ],
)
def test_errors_of_providers_are_understood(error, again, says):
    assert is_transient(error) is again
    assert says in explain(error)


@pytest.mark.parametrize(
    ("claim", "quote", "kept"),
    [  # The first two are what qwen3:4b made of these quotes.
        (
            "Blue light filtering lenses reduce digital eye strain",
            "The available evidence does not support the use of these lenses for eye strain",
            False,
        ),
        (
            "The lenses improve sleep",
            "The sleep hypothesis is plausible but not yet backed by robust trials",
            False,
        ),
        ("They don\u2019t help", "Current evidence suggests they do not help most users", True),
        ("Bills fall by 24%", "Households cut their heating bills by 24% on average", True),
        ("Nobody saved money", "Households saved 24% on average", False),
        ("Notable savings", "Heating bills fell a lot", True),  # "not" only as a word of its own
    ],
)
def test_a_claim_never_says_the_opposite_of_its_quote(claim, quote, kept):
    [found] = tidy_findings([{"claim": claim, "quote": quote, "source": "E1"}], 6)
    assert found["claim"] == (claim if kept else quote)


@pytest.mark.parametrize(
    ("top", "said", "odds"),
    [
        ([(" yes", 0.75), (" No", 0.25)], " yes", {"yes": 0.75, "no": 0.25}),
        ([(" It", 0.6), ("yes", 0.1), (" yes", 0.2), (" no", 0.1)], "", {"yes": 0.75, "no": 0.25}),
        ([(" It", 0.99), (" yes", 0.01)], " It", {}),  # it says something else
        (None, " No", {"yes": 0, "no": 1}),  # an older Ollama tells no more than the word
        (None, " It", {}),
    ],
)
async def test_a_local_model_tells_how_sure_it_is(top, said, odds):
    llm, asked = ChatLLM(QWEN), []

    def answer(request):
        asked.append(json.loads(request.content))
        line = {"message": {"role": "assistant", "content": said}, "done": False}
        if top:
            best = [{"token": token, "logprob": math.log(p)} for token, p in top]
            line["logprobs"] = [best[0] | {"top_logprobs": best}]
        end = {"message": {"role": "assistant", "content": ""}, "done": True}
        return httpx.Response(200, text=f"{json.dumps(line)}\n{json.dumps(end)}")

    llm.judge._async_client = AsyncClient(transport=httpx.MockTransport(answer))
    heard = []
    [found] = await llm.odds("Is it so?", ["Heat pumps save money."], lambda *it: heard.append(it))
    assert found == pytest.approx(odds) and heard == [(0, found)]
    [body] = asked
    assert body["options"]["num_predict"] == 1 and body["logprobs"] and body["think"]
    last = body["messages"][-1]
    assert (last["role"], last["content"]) == ("assistant", "Answer:") and last["thinking"]


async def test_a_longer_word_is_known_by_its_first_piece():
    reply = AIMessage(" un", response_metadata={"logprobs": []})
    assert chances(reply, ("yes", "no", "unclear"))["unclear"] == 1


async def test_a_local_model_is_asked_one_thing_at_a_time():
    llm, at_work = ChatLLM(QWEN), []

    class Model:
        async def ainvoke(self, _):
            at_work.append(1)
            assert len(at_work) == 1
            await asyncio.sleep(0.01)
            at_work.pop()
            return AIMessage(" yes")

    llm.judge = Model()
    await asyncio.gather(*(llm.odds("s", ["a", "b"]) for _ in range(3)))
    assert not at_work


DRAFT = """## Short answer

Homes saved 24 percent [1]. Pumps are quiet. "Most" pay less. [2, 3]

- **Gas:** no savings [2]
1. Ask for the output at minus 15 degrees in the coldest weeks

## Open questions

- What do pumps cost in the coldest weeks?"""


def test_a_single_statement_can_be_replaced():
    assert by_sentence(DRAFT, lambda sentence: sentence) == DRAFT
    new = replace_statement(DRAFT, "Homes saved 24 percent.", "Some homes saved 24 percent")
    assert "\nSome homes saved 24 percent [1]. Pumps are quiet." in new
    assert "- **Gas:**" not in replace_statement(DRAFT, "**Gas:** no savings", "")
    assert replace_statement(DRAFT, "Pumps are quiet.", "x") == DRAFT  # it cites nothing


def test_forgotten_citations_are_added_where_a_quote_was_repeated():
    quote = "At minus 15 degrees the pumps gave less output in the coldest weeks of the year."
    sources = [{"n": 4, "evidence": [{"quote": quote}]}, {"n": 5, "evidence": [{"quote": "Else."}]}]
    cited = cite_quotes(DRAFT, sources)
    assert "1. Ask for the output at minus 15 degrees in the coldest weeks [4]\n" in cited
    assert cited.replace(" [4]", "") == DRAFT  # nothing else is touched, and no open question
    assert without_end(DRAFT).endswith("coldest weeks") and without_end("No end.") == "No end."


def test_a_sentence_that_sums_up_several_sources_gets_all_of_them():
    quotes = {
        1: "92 percent of companies that tried a four-day week made it permanent.",
        5: "Another reported a 30 percent improvement in productivity after a trial of 12 weeks.",
        9: "Critics say it may not pay for small businesses that can't benefit from automation.",
    }
    sources = [{"n": n, "evidence": [{"quote": quote}]} for n, quote in quotes.items()]
    trials = "In trials, 92% of companies made the four-day week permanent, and one reported 30% "
    trials += "more productivity."
    limits = "It may not pay for small businesses that automation does not benefit."
    rest = "It is a matter of taste, as many things in life are."
    assert cite_quotes(f"## Short answer\n\n{trials} {limits} {rest}", sources) == (
        f"## Short answer\n\n{trials[:-1]} [1, 5]. {limits[:-1]} [9]. {rest}"
    )
    # A figure that nobody gives is no reason to leave the sentence alone: now somebody objects.
    wrong = "Of the companies that tried it, 97 percent made the four-day week permanent."
    [statement] = cited_statements(cite_quotes(wrong, sources))
    assert statement["cited"] == [1] and "97" in unsupported_numbers(statement, sources)
    assert cite_quotes(trials, []) == trials


def test_parts_of_a_sentence_that_cite_a_source_of_their_own():
    said = "In 2024, 22% of firms offered it [1], 62% of them had lower costs [2], "
    said += "and 61% paid their people as much [2, 3]."
    assert [(p["text"], p["cited"]) for p in parts_of(said)] == [
        ("In 2024, 22% of firms offered it", [1]),
        ("62% of them had lower costs", [2]),
        ("61% paid their people as much", [2, 3]),
    ]
    [statement] = cited_statements(said)
    assert statement["cited"] == [1, 2, 3] and len(statement["parts"]) == 3
    for whole in (
        "A Cochrane review [1] and other reviews [4] find no difference between the two.",
        "Sales rose by 3 percent in May [1], because prices fell in the whole country [2].",
        "Sales rose by 3 percent in May [1][2].",
        "Sales rose by 3 percent in May [1], and prices fell in June [2], or so they say.",
    ):
        assert parts_of(whole) == []
    assert "parts" not in cited_statements("Sales rose by 3 percent in May [1].")[0]


def test_initials_and_short_forms_end_no_sentence():
    first = "A review says that Juliet B. Schor studied 245 firms"
    second = "Prices in the U.S. Midwest fell"
    found = cited_statements(f"{first} [7]. {second} [1].")
    assert [s["text"] for s in found] == [f"{first}.", f"{second}."]
    assert [s["text"] for s in cited_statements("Better? No. The gain is small [2].")] == [
        "The gain is small."
    ]


def test_the_year_of_a_source_and_the_word_source_are_no_mistakes():
    source = {"n": 1, "date": "2025-03-04", "evidence": [{"quote": "Homes saved 24 percent."}]}
    said = {"text": "A study of 2025 says that homes saved 24 percent.", "cited": [1]}
    assert unsupported_numbers(said, [source]) is None
    assert "2024" in unsupported_numbers(said | {"text": "In 2024 it was so."}, [source])
    assert without_citations("Source [1] says so, and sources [2, 3] agree [2].") == (
        "Source 1 says so, and sources 2, 3 agree."
    )
