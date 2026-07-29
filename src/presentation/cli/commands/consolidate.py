"""`acervo consolidate <ids...>` — reconsolidates assertion[] -> graph, no LLM call."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser(
        "consolidate", help="reconsolidate assertion[] -> graph, without calling an LLM")
    parser.add_argument("ids", nargs="+", type=int)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    container = build()
    result = container.consolidate(args.ids)
    print(f"consolidated: {result['entities']} entities affected")
    return 0
