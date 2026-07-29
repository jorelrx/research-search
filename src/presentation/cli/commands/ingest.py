"""`acervo ingest <ids...>` — structures a book and writes it to the acervo."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("ingest", help="structure and write books to the acervo")
    parser.add_argument("ids", nargs="+", type=int)
    parser.add_argument("--force", action="store_true",
                        help="ignore the minimum-coverage gate")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    container = build()
    ok, failed = 0, []
    for book_id in args.ids:
        try:
            container.ingest_book(book_id, force=args.force)
            ok += 1
        except Exception as error:                                     # noqa: BLE001
            print(f"    FAILED: {error}\n")
            failed.append(book_id)
    print(f"balance: {ok} ingested · {len(failed)} failed"
          + (f" ({', '.join(map(str, failed))})" if failed else ""))
    return 1 if failed else 0
