"""`acervo discover "<term>"` — searches Gutendex for candidates."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("discover", help="search Gutendex for candidates")
    parser.add_argument("term")
    parser.add_argument("--language", default=None)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--ingest-all", action="store_true", dest="ingest_all")
    parser.add_argument("--reingest", action="store_true")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    # Printing between stages is safe: no live region runs while none is open.
    with RichProgress() as progress:
        progress.begin_stage("loading models")
        try:
            container = build(progress=progress)
        finally:
            progress.end_stage()

        progress.begin_stage(f'searching Gutendex for "{args.term}"')
        try:
            found = container.discover_books(
                args.term, language=args.language, limit=args.limit)
        finally:
            progress.end_stage()

        # The table goes to stdout while the panel redraws on stderr — pause it.
        with progress.paused():
            if not found:
                print("nothing found.")
                return 1

            print(f"\n {'id':>7}  {'title':45s} {'author':28s} {'lang':4s} "
                  f"{'downloads':>10s}")
            for raw in found:
                authors = ", ".join(a["name"] for a in raw.get("authors", [])) or "—"
                languages = ",".join(raw.get("languages", []))
                print(f" {raw['id']:>7}  {raw['title'][:45]:45s} {authors[:28]:28s} "
                      f"{languages[:4]:4s} {raw.get('download_count', 0):>10,}")
            ids = " ".join(str(b["id"]) for b in found[:5])
            print(f"\n ingest:  acervo ingest {ids}\n")

        if args.ingest_all:
            for raw in found:
                container.ingest_book(raw["id"], reingest=args.reingest)
    return 0
