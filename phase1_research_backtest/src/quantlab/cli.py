"""Unified command-line entry point for the Phase 1 learning project."""

from __future__ import annotations

import argparse
from importlib import import_module
from typing import Sequence


COMMAND_MODULES = {
    "analyze": "quantlab.analysis",
    "backtest": "quantlab.week4_5_demo",
    "compare": "quantlab.week6_demo",
    "validate": "quantlab.week7_demo",
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="quantlab",
        description="Phase 1 research and backtesting learning project.",
    )
    parser.add_argument(
        "command",
        choices=tuple(COMMAND_MODULES),
        help="analyze data, run one backtest, compare strategies, or validate parameters",
    )
    parser.add_argument(
        "arguments",
        nargs=argparse.REMAINDER,
        help="arguments forwarded to the selected exercise",
    )
    args = parser.parse_args(argv)
    command_module = import_module(COMMAND_MODULES[args.command])
    return command_module.main(args.arguments)


if __name__ == "__main__":
    raise SystemExit(main())
