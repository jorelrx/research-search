"""`acervo remove <ids...>` — deletes the book from every store."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("remove", help="delete the book from the acervo")
    parser.add_argument("ids", nargs="+", type=int)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    removed = []
    with RichProgress() as progress:
        progress.begin_stage("loading models")
        try:
            container = build(progress=progress)
        finally:
            progress.end_stage()

        # One stage per book rather than a bar: `RemoveBook` is four store
        # deletions, not a loop worth counting.
        for book_id in args.ids:
            progress.begin_stage(f"removing {book_id} from Neo4j, Qdrant, Postgres")
            try:
                container.remove_book(book_id)
            finally:
                progress.end_stage()
            removed.append(book_id)

    for book_id in removed:
        print(f"removed: {book_id}")
    return 0
