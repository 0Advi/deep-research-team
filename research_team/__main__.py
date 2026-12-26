"""Starts the app: research-team, or python -m research_team."""

import argparse
import asyncio
import os
import runpy
import sys
import webbrowser

import uvicorn

from .auth import Auth
from .config import load_settings
from .server import create_app

OTHERS = {  # other programs of this package, by the word that starts them
    "password": "set or change the password",
    "mcp_server": "lend the team to other AI tools, over the Model Context Protocol",
    "evals": "measure how well the team works",
    "showcase": "record research, and build a page that plays it back",
}


def arguments() -> argparse.Namespace:
    listed = "\n".join(f"  {name:12}{does}" for name, does in OTHERS.items())
    parser = argparse.ArgumentParser(
        prog="research-team",
        description="A team of AI agents that researches a question and proves its report.",
        epilog=f"Other programs:\n{listed}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    port = int(os.environ.get("PORT", "8000"))
    parser.add_argument("--port", type=int, default=port, help="where to listen (%(default)s)")
    parser.add_argument("--open", action="store_true", help="open the page in your browser")
    return parser.parse_args()


async def serve(server: uvicorn.Server, address: str | None) -> None:
    async def greet() -> None:
        while not server.started:
            await asyncio.sleep(0.1)
        await asyncio.to_thread(webbrowser.open, address)

    greeting = asyncio.create_task(greet()) if address else None
    try:
        await server.serve()
    finally:
        if greeting:
            greeting.cancel()


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in OTHERS:
        name = sys.argv.pop(1)
        return runpy.run_module(f"research_team.{name}", run_name="__main__", alter_sys=True)
    args, settings = arguments(), load_settings()
    if not settings.local_only and not Auth(settings.data_dir).has_password():
        sys.exit(
            "Other computers could reach the app at this address, so it needs a password first. "
            "Run: python -m research_team.password"
        )
    config = uvicorn.Config(
        create_app(settings),
        host=settings.bind_host,
        port=args.port,
        timeout_graceful_shutdown=2,
    )
    address = f"http://localhost:{args.port}" if args.open else None
    asyncio.run(serve(uvicorn.Server(config), address))


if __name__ == "__main__":
    main()
