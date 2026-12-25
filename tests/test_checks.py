import json
import socket

import httpx
import pytest
from langchain_core.messages import AIMessage
from ollama import AsyncClient

from research_team import web
from research_team.errors import ModelCutOffError, explain, is_transient
from research_team.library import Library, relevant_parts
from research_team.llm import ChatLLM, Model
from research_team.schemas import Extraction, FactCheck, Review, Ruling
from research_team.verify import (
    citation_problems,
    cited_statements,
    number_sources,
    quote_in_text,
    strip_unknown_citations,
    tidy_findings,
    unsupported_numbers,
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
    answers = [web.DDGSException("No results found."), None]

    class FakeSearch:
        def __init__(self, timeout):
            pass

        def text(self, query, max_results):
            if error := answers.pop(0):
                raise error
            return [{"href": "https://example.com", "title": "Long " * 60, "body": "b"}]

    async def no_wait(_):
        pass

    monkeypatch.setattr(web, "DDGS", FakeSearch)
    monkeypatch.setattr(web.asyncio, "sleep", no_wait)
    [result] = await web.search_web("q")
    assert answers == [] and len(result["title"]) <= 110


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
        self.llm, self.asked = ChatLLM(QWEN), []

        class Model:
            def __init__(self, thinks):
                self.thinks = thinks

            def with_structured_output(self, schema, **_):
                self.schema = schema
                return self

            async def ainvoke(model, _):
                self.asked.append((model.schema.__name__, model.thinks))
                raw = AIMessage(
                    "", response_metadata={"done_reason": ends if model.thinks else "stop"}
                )
                return {"raw": raw, "parsed": model.schema.model_construct(**answer)}

        self.llm.model, self.llm.free_model = Model(False), Model(True)


async def test_a_local_model_thinks_before_it_rules_and_only_then():
    local = Thinkers()
    for schema in (Ruling, Review, FactCheck):
        await local.llm.decide(schema, "", "", {})
    assert local.asked == [("Ruling", True), ("Review", False), ("FactCheck", False)]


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
    assert [m["role"] for m in first] == ["system", "user"] and second[:2] == first
    [thoughts] = second[2:]
    assert thoughts["role"] == "assistant" and not thoughts.get("content")
    assert 0 < len(thoughts["thinking"]) < 10_000 and thoughts["thinking"].endswith("Hmm. ")
    assert all(body["think"] for body in asked)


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
    assert web.paper(record) == {
        "url": "https://doi.org/10.1/x",
        "title": "Heat & cold (Energy, 2025)",
        "text": "Savings were 24 percent.",
        "date": "2025",
        "authors": "Meyer, Anna",
    }
    assert web.paper(record | {"issued": {"date-parts": [[None]]}})["title"].endswith("(Energy)")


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
