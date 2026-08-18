"""`acervo ingest <ids...>` — structures a book and writes it to the acervo."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("ingest", help="structure and write books to the acervo")
    parser.add_argument("ids", nargs="+", type=int)
    parser.add_argument("--reingest", action="store_true",
                        help="delete the book and ingest it from scratch, "
                             "ignoring the minimum-coverage gate")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    ingested, skipped, failed = 0, 0, []
    # The live region wraps the whole run: `build()` alone loads BGE-M3, which
    # is already worth a spinner.
    with RichProgress() as progress:
        progress.begin_stage("loading models")
        try:
            container = build(progress=progress)
        finally:
            progress.end_stage()

        for book_id in args.ids:
            try:
                result = container.ingest_book(book_id, reingest=args.reingest)
                # A skip already announced itself through progress.note; counting
                # it as "ingested" here would contradict that note in the same
                # breath and hide the one signal this feature exists to give.
                if result["skipped"]:
                    skipped += 1
                else:
                    ingested += 1
            except Exception as error:                                 # noqa: BLE001
                progress.note(f"FAILED: {error}")
                failed.append(book_id)
    print(f"balance: {ingested} ingested · {skipped} skipped · {len(failed)} failed"
          + (f" ({', '.join(map(str, failed))})" if failed else ""))
    return 1 if failed else 0
