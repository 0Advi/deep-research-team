import argparse
import asyncio
import sys
from pathlib import Path

import uvicorn
from starlette.staticfiles import StaticFiles

from ..config import load_settings
from ..errors import explain
from . import __doc__ as told
from .build import build
from .record import record

LINK = "https://github.com/0Advi/deep-research-team"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m research_team.showcase",
        description=told,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    what = parser.add_subparsers(dest="what", required=True)
    one = what.add_parser("record", help="do real research and keep a recording of it")
    one.add_argument("question")
    one.add_argument("--model", default="", help="such as ollama:qwen3:4b")
    one.add_argument("--depth", default="quick", choices=("quick", "normal", "thorough"))
    one.add_argument("--ask", action="append", default=[], help="then ask the report this")
    one.add_argument("--settle", action="store_true", help="look into disagreements")
    site = what.add_parser("build", help="write the site")
    site.add_argument("--out", type=Path, default=Path("site"))
    site.add_argument("--link", default=LINK, help="where the code is")
    show = what.add_parser("serve", help="show the site on this computer")
    show.add_argument("--out", type=Path, default=Path("site"))
    show.add_argument("--port", type=int, default=8080)
    return parser.parse_args()


def main() -> None:
    args = arguments()
    try:
        if args.what == "build":
            count = build(args.out, args.link)
            print(f"Wrote {args.out}/ with {count} recordings. To look at it, run the same command")
            print("with serve instead of build.")
        elif args.what == "serve":
            print(f"The site is at http://localhost:{args.port}. Press Ctrl+C to stop.")
            files = StaticFiles(directory=args.out, html=True)
            uvicorn.run(files, host="127.0.0.1", port=args.port, log_level="warning")
        else:
            chosen = {"depth": args.depth, "settle_disagreements": args.settle}
            settings = load_settings()
            path = asyncio.run(record(settings, args.question, args.model, args.ask, **chosen))
            print(f"Saved {path}")
    except Exception as error:
        sys.exit(explain(error))


if __name__ == "__main__":
    main()
