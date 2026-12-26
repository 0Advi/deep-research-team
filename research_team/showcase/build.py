"""The real page with recordings behind it, as a folder that any web server can show."""

import json
import re
import shutil
from collections.abc import Iterable
from pathlib import Path

from ..server import PAGE_POLICY, STATIC
from .record import FOLDER

HERE = Path(__file__).parent
OWN = ("api.js", "edition.js", "edition.css")  # in place of the app's own, or in addition
LEFT_OUT = ("manifest.webmanifest", "icon-192.png")  # only a real app can be installed
BANNER = """<aside id="edition" aria-label="About this page">
  <p><strong>A recording of real research.</strong> <span id="edition-how"></span></p>
  <a href="{link}">See the code, and run it yourself</a>
</aside>
"""


def recordings(folder: Path = FOLDER) -> list[dict]:
    """The newest first."""
    found = [json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))]
    return sorted(found, key=lambda kept: kept["run"]["created"], reverse=True)


def page(html: str, link: str, modules: Iterable[str] = ()) -> str:
    """index.html for a place that need not be the root of a site, and that sets no headers. It
    names all `modules` at once, so that the browser need not find them one behind the other."""
    html = html.replace('"/static/', '"static/')
    html = re.sub(r"<link rel=\"manifest\"[^>]*>\n", "", html)
    policy = PAGE_POLICY.replace("; frame-ancestors 'none'", "")  # only a header can say this
    head = f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
    html = html.replace("<title>", f"{head}<title>", 1)
    links = ['<link rel="stylesheet" href="static/edition.css">']
    links += [f'<link rel="modulepreload" href="{module}">' for module in modules]
    html = html.replace("</head>", "\n".join([*links, "</head>"]), 1)
    return html.replace("<body>\n", f"<body>\n{BANNER.format(link=link)}", 1)


def build(out: Path, link: str, folder: Path = FOLDER) -> int:
    """Write the site into `out`. Returns how many recordings it has."""
    kept = recordings(folder)
    if not kept:
        raise FileNotFoundError("There are no recordings yet. Make one with `record`.")
    if out.exists():
        if not (out / "recorded" / "index.json").exists():
            raise FileExistsError(f"{out} holds something else. Choose another folder.")
        shutil.rmtree(out)
    shutil.copytree(STATIC, out / "static", ignore=shutil.ignore_patterns(*LEFT_OUT))
    for name in OWN:
        shutil.copy(HERE / name, out / "static" / name)
    entry = "app.js"  # that one is asked for under another name, with a version behind it
    modules = [m for m in sorted(out.glob("static/**/*.js")) if m.name not in (entry, "theme.js")]
    names = [module.relative_to(out).as_posix() for module in modules]
    (out / "index.html").write_text(page((STATIC / "index.html").read_text(), link, names))
    (out / ".nojekyll").touch()  # GitHub would otherwise leave out files that begin with "_"
    questions = [item["run"]["question"] for item in kept]
    edition = out / "static" / "edition.js"
    edition.write_text(edition.read_text().replace("[] /* questions */", json.dumps(questions)))
    for item in kept:
        place = out / "recorded" / item["run"]["id"]
        place.mkdir(parents=True)
        for name, text in item.pop("files").items():
            (place / name).write_text(text)
        (place / "words.json").write_text(json.dumps(item.pop("words"), ensure_ascii=False))
        parts = {key: item[key] for key in ("events", "trace")}
        (place / "run.json").write_text(json.dumps(parts, ensure_ascii=False))
    index = {"runs": [item["run"] for item in kept], "models": kept[0]["models"]}
    (out / "recorded" / "index.json").write_text(json.dumps(index, ensure_ascii=False))
    return len(kept)
