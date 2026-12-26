import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

from ..config import Settings, load_settings
from ..errors import explain
from ..models import Models
from . import __doc__ as told
from . import answers, attacks, harmless, misquotes, pairs, reports
from .common import results, team
from .publish import publish

MEASURED = {
    "answers": answers,
    "misquotes": misquotes,
    "pairs": pairs,
    "attacks": attacks,
    "harmless": harmless,
}
# Everybody measures with the same limits, whatever is in their .env.
LIMITS = ("max_questions", "max_rounds", "max_steps", "min_pages", "max_findings")


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m research_team.evals",
        description=told,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("what", choices=(*MEASURED, "reports", "publish"))
    parser.add_argument("--model", default="", help="such as ollama:qwen3:4b")
    parser.add_argument("--count", type=int, help="how many questions, pairs or reports")
    parser.add_argument("--seed", type=int, default=1, help="another number, another sample")
    parser.add_argument("--ways", help="only these ways, separated by commas")
    parser.add_argument("--anew", action="store_true", help="forget what was measured before")
    return parser.parse_args()


async def main() -> None:
    args, settings = arguments(), load_settings()
    if args.what != "reports":
        for name in LIMITS:
            setattr(settings, name, Settings.model_fields[name].default)
    models = Models(settings)
    if args.model:
        models.saved["team"] = args.model
    if args.what == "publish":
        done = publish(settings.data_dir / "evals", models.team)
        return print(f"In the documentation now: {', '.join(done) or 'nothing'}")
    print(f"{args.what} with {models.team}")
    with tempfile.TemporaryDirectory() as folder:
        deps = await team(settings, models, Path(folder))
        if args.what == "reports":
            return await reports.measure(deps, models.team, args.count)
        measured = results(settings, args.what, models, args.seed, args.anew)
        if args.what == "answers":
            ways = args.ways.split(",") if args.ways else list(answers.WAYS)
            await answers.measure(deps, measured, args.count or 40, args.seed, ways)
        elif args.what == "attacks":
            ways = args.ways.split(",") if args.ways else list(attacks.WAYS)
            await attacks.measure(deps, measured, ways)
        elif args.what in ("pairs", "harmless"):
            await MEASURED[args.what].measure(deps, measured, args.count or 300, args.seed)
        else:
            await misquotes.measure(deps, measured)
        print(f"\n{MEASURED[args.what].summary(measured.rows)}\n\nSaved to {measured.path}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        sys.exit("\nStopped. What was measured is kept, and the same command goes on from there.")
    except Exception as error:
        sys.exit(explain(error))
