"""`acervo remove <ids...>` — deletes the book from every store."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("remove", help="delete the book from the acervo")
    parser.add_argument("ids", nargs="+", type=int)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    container = build()
    for book_id in args.ids:
        container.remove_book(book_id)
        print(f"removed: {book_id}")
    return 0
