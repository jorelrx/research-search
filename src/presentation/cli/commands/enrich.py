"""`acervo enrich <ids...>` — runs only the LLM knowledge stage on an already-ingested book."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser(
        "enrich", help="run only the LLM knowledge stage on an already-ingested book")
    parser.add_argument("ids", nargs="+", type=int)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    with RichProgress() as progress:
        progress.begin_stage("loading models")
        try:
            container = build(progress=progress)
        finally:
            progress.end_stage()

        for book_id in args.ids:
            # The command owns the stage name; `Enrich` only counts windows.
            progress.begin_stage(f"enriching {book_id}")
            try:
                result = container.enrich(book_id)
            finally:
                progress.end_stage()
            progress.note(f"book {book_id}: {result['windows']} windows · "
                           f"{result['ok']} ok · {result['error']} error")
    return 0
