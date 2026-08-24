"""`acervo reindex [<ids...>]` — rebuild vectors from the text in Postgres.

For when Qdrant is wrong and Postgres is not: a corrupt index, a change of
window policy, a collection recreated from scratch. Never touches the network,
the parser, or the coverage gate — the text is already the source of truth.
"""
from __future__ import annotations

import argparse
from typing import Any

from infrastructure.persistence.postgres.connection import connect
from presentation.cli.container import build
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser(
        "reindex", help="rebuild a book's vectors from the text already stored")
    parser.add_argument("ids", nargs="*", type=int,
                        help="book ids. Omitted: every completed book")
    parser.set_defaults(func=run)


def _completed_books() -> list[int]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT book_id FROM ingestion WHERE stage = 'completed' ORDER BY book_id"
        ).fetchall()
    return [row[0] for row in rows]


def run(args: argparse.Namespace) -> int:
    books = args.ids or _completed_books()
    if not books:
        print('acervo empty. run:  acervo discover "<term>"')
        return 1

    written: list[tuple[int, int]] = []
    with RichProgress() as progress:
        progress.begin_stage("loading the embedding model")
        try:
            container = build(progress=progress)
        finally:
            progress.end_stage()

        for book_id in books:
            written.append((book_id, container.reindex_book(book_id)))

    total = sum(points for _, points in written)
    print()
    for book_id, points in written:
        print(f" {book_id:>7}  {points:>6} vectors")
    print(f"\n {len(written)} book(s) · {total} vectors\n")
    return 0
