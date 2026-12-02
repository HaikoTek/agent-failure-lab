"""Command line: python -m agent_failure_lab demo [SCENARIO]"""

from __future__ import annotations

import argparse
import importlib
import sys

from .scenarios import SCENARIOS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent_failure_lab")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="run a failure scenario")
    demo.add_argument("scenario", nargs="?", default="01-runaway-loop", choices=sorted(SCENARIOS))
    demo.add_argument("--seed", type=int, default=None, help="override the scenario's fixed seed")
    args = parser.parse_args(argv)

    module = importlib.import_module(SCENARIOS[args.scenario])
    kwargs = {} if args.seed is None else {"seed": args.seed}
    print(module.report(**kwargs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
