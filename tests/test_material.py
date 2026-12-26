"""What the team works with: files, pages that the user names, and quotes shown in their place."""

import io
import zipfile

import pytest
from test_api import follow

from research_team.library import Library, docx_text
from research_team.papers import authors
from research_team.researcher import title_of
from research_team.verify import LEFT_OUT_HERE, around
from research_team.web import FetchError

TEXT = f"""Published: 2025-03-04
We followed 77 homes in the far north for one winter. Homes that had been heated with electric \
radiators before cut their heating bills by 24 percent on average. Homes that had used gas saved \
nothing, and one in five of them paid more than in the year before.
{LEFT_OUT_HERE}
At minus 15 degrees the pumps delivered two thirds of the heat that they were rated for."""


@pytest.mark.parametrize(
    ("quote", "before", "after"),
    [
        ("cut their heating bills by 24 percent on average.", "electric radiators before", "Homes"),
        ("We followed 77 homes in the far north", "", "for one winter."),
        # Nothing from the other side of what was left out
        (
            "the pumps delivered two thirds of the heat",
            "At minus 15 degrees",
            "that they were rated",
        ),
        ("this is nowhere to be found in it", "", ""),
    ],
)
def test_a_quote_is_shown_with_what_stands_around_it(quote, before, after):
    left, right = around(quote, TEXT)
    assert left.endswith(before) and right.startswith(after)
    assert LEFT_OUT_HERE not in left + right and "Published" not in left


def test_long_surroundings_are_cut_at_a_sentence_or_at_least_at_a_word():
    long = "One thing. " + "Many words follow here " * 30 + "and then the quote stands here. "
    left, right = around("and then the quote stands here", long + "It goes on. " * 60)
    assert left.startswith("… ") and len(left) < 270 and "  " not in left
    assert right.endswith("It goes on.") and len(right) <= 260
    assert around("東京の調査が新しい", "前の文です。東京の調査が新しい。次の文。") == (
        "前の文です。",
        "。次の文。",
    )


def word_file(*paragraphs, extra=""):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    xml = f'{extra}<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return file.getvalue()


def test_word_files_and_saved_pages_are_read(tmp_path):
    library = Library(tmp_path / "library.db")
    library.add("notes.docx", word_file("Our house used 900 litres of oil.", "Then came the pump."))
    page = b"<html><head><title>T</title></head><body><article><p>" + b"Pumps like it warm. " * 20
    library.add("page.html", page + b"</p></article><script>alert(1)</script></body></html>")
    assert library.search("litres of oil")[0]["title"] == "notes.docx, part 1"
    assert "alert" not in library.search("pumps warm")[0]["text"]
    for name, data in (("old.doc", b"x"), ("odd.docx", b"no archive"), ("photo.jpg", b"\xff\xd8")):
        with pytest.raises(ValueError):
            library.add(name, data)


def test_a_word_file_can_load_nothing_else(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    trick = f'<!DOCTYPE d [<!ENTITY e SYSTEM "file://{secret}">]>'
    assert "secret" not in docx_text(word_file("Before &e; after", extra=trick))


def test_a_page_of_the_web_can_be_added_to_the_documents(open_client, deps):
    fetch = deps.fetch

    async def careful(url):
        if "shut" in url:
            raise FetchError("The site answered with error 403")
        return await fetch(url)

    deps.fetch = careful
    with open_client() as client:
        added = client.post("/api/documents/page", json={"address": "example.org/pumps"}).json()
        assert added["link"] == "https://example.org/pumps" and added["name"].startswith(
            "Heat pumps"
        )
        assert client.get("/api/documents").json() == [added]
        shut = client.post("/api/documents/page", json={"address": "https://shut.example/x"})
        assert shut.status_code == 422 and "error 403." in shut.json()["detail"]
        # It is no secret, so a model of a provider may find it. A file of one's own it may not.
        deps.library.add("diary.txt", b"Dear diary, the heat pumps came today, and I am glad. " * 9)
        assert len({r["title"] for r in deps.library.search("heat pumps")}) == 2
        [found] = {r["link"] for r in deps.library.search("heat pumps", only_public=True)}
        assert found == added["link"]


def test_researchers_start_from_the_pages_in_the_question(open_client, deps):
    seen = []
    act = deps.llm.act

    async def watch(messages, tools, data):
        seen.append(messages[1].content)
        return await act(messages, tools, data)

    deps.llm.act = watch
    question = "Is this right about heat pumps: https://example.org/pumps, and why?"
    with open_client() as client:
        body = {"question": question, "depth": "quick"}
        run = client.post("/api/runs", json=body).json()
        events = follow(client, run["id"], "done")
    assert "start from them" in seen[0] and '<source id="https://example.org/pumps">' in seen[0]
    report = next(e for e in events if e["type"] == "report")
    assert "https://example.org/pumps" in {s["url"] for s in report["sources"]}
    shown = "".join(e["before"] + e["after"] for s in report["sources"] for e in s["evidence"])
    assert "77 homes" in shown


def test_titles_and_authors():
    assert title_of("Published: 2025-01-01\n# Heat pumps today\nText") == "Heat pumps today"
    assert title_of("Hi\n") == ""
    people = [{"given": "Anna", "family": "Meyer"}, {"family": "Kim"}, {"name": "A group"}]
    assert authors(people) == "Meyer, Anna and Kim"
