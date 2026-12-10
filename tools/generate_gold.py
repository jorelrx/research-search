"""Generates literal gold questions for a book the acervo already holds.

    python tools/generate_gold.py 34901
    python tools/generate_gold.py 34901 --phrase 6 --rare-term 2 --dry-run

Covers the three kinds that need no judgement about meaning — `phrase`,
`phrase_stopword` and `rare_term` — because for those the question IS a string
of the book. `spelling_drift`, `thematic_native` and `thematic_cross` need a
person who read it, and stay hand-written.

The guarantee: every candidate is filtered through
`verify_gold.PostgresCorpus.books_containing`, the same function the verifier
uses. A literal that occurs nowhere is the verifier's error, and one that occurs
in several books is its warning; neither can reach the file, because both are
excluded by the same comparison that lets a candidate through.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import gold                                             # noqa: E402
import gold_file                                        # noqa: E402
import verify_gold                                      # noqa: E402
from application.evaluation.generate_gold import (      # noqa: E402,F401
    DEFAULTS, STOPWORD_RATIO, _MAX_LOOKUPS, generate, unique_to,
)

_unique_to = unique_to  # the name the tests and older callers know

def _book_row(book_id: int) -> tuple[str, str]:
    """(title, language) for a book, from the acervo's own table."""
    from infrastructure.persistence.postgres.connection import connect

    with connect() as connection:
        row = connection.execute(
            "SELECT b.title, coalesce((SELECT code FROM book_language"
            " WHERE book_id = b.id ORDER BY position LIMIT 1), 'en')"
            " FROM book b WHERE b.id = %s",
            (book_id,),
        ).fetchone()
    if row is None:
        raise SystemExit(
            f"book {book_id} is not ingested. run:  POST /books/{book_id}/ingest")
    return row[0], row[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book_id", type=int)
    parser.add_argument("--phrase", type=int, default=DEFAULTS["phrase"])
    parser.add_argument("--phrase-stopword", type=int,
                        default=DEFAULTS["phrase_stopword"], dest="phrase_stopword")
    parser.add_argument("--rare-term", type=int, default=DEFAULTS["rare_term"],
                        dest="rare_term")
    parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="print the candidates without writing the file")
    args = parser.parse_args()

    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = verify_gold.PostgresCorpus()
    fragments = FragmentRepository().for_book(args.book_id)
    if not fragments:
        raise SystemExit(
            f"book {args.book_id} has no fragment in Postgres. "
            f"run:  POST /books/{args.book_id}/ingest")

    entries = generate(args.book_id, corpus, fragments, wanted={
        "phrase": args.phrase, "phrase_stopword": args.phrase_stopword,
        "rare_term": args.rare_term,
    })

    path = gold.BOOKS / f"{args.book_id}.json"
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    else:
        title, language = _book_row(args.book_id)
        existing = gold_file.empty(args.book_id, title, language)

    merged, added = gold_file.merge(existing, entries)

    # A silent write into tests/ is the one thing here nobody would see happen.
    for built in added:
        print(f"  {built['id']:<32} {built['kind']:<16} "
              f"{built['expect']['contains']}")
    skipped = len(entries) - len(added)
    print(f"\n{len(added)} added, {skipped} already present"
          f"{' (dry run, nothing written)' if args.dry_run else ''}")

    if not args.dry_run and added:
        path.write_text(
            json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
