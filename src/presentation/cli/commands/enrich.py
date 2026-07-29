"""`acervo enrich <ids...>` — runs only the LLM knowledge stage on an already-ingested book."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser(
        "enrich", help="run only the LLM knowledge stage on an already-ingested book")
    parser.add_argument("ids", nargs="+", type=int)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    container = build()
    for book_id in args.ids:
        container.enrich(book_id)
    return 0
