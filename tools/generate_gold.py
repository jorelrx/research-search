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
import gold_candidates                                  # noqa: E402
import gold_file                                        # noqa: E402
import verify_gold                                      # noqa: E402
from domain.chunking.fragment import Fragment           # noqa: E402

# Below this share of surviving lexemes a phrase is one the search's lexical
# half can barely see. Measured against the hand-written set: the stopword
# questions sit at 0.13-0.33 and the plain ones at 0.44-0.57.
STOPWORD_RATIO = 0.35

# How many corpus lookups to spend before giving up on a kind. Each is a full
# sequential scan over the book's indexable fragments — `books_containing`
# wraps the needle in `lower(translate(...))`, so the trigram index on the bare
# `text` column cannot cover it. The cap keeps a book with poor candidates from
# paying for that scan once per candidate in the whole text.
_MAX_LOOKUPS = 60

DEFAULTS = {"phrase": 4, "phrase_stopword": 3, "rare_term": 3}


def _unique_to(corpus: verify_gold.Corpus, book_id: int, text: str) -> bool:
    """The whole correctness argument, in one comparison.

    Empty would be the verifier's `literal not found`; more than one would be
    its `literal occurs in N books`, and an ambiguous literal measures luck
    rather than retrieval.
    """
    return corpus.books_containing(text) == {book_id}


def generate(book_id: int, corpus: verify_gold.Corpus, fragments: list[Fragment],
             wanted: dict[str, int]) -> list[dict]:
    """The gold entries for one book, in file order: phrases then terms."""
    usable = gold_candidates.usable(fragments)
    config = next((f.fts_config for f in usable), "simple")

    sentences = gold_candidates.sentence_candidates(fragments)
    phrase_pool: list[str] = []
    stopword_pool: list[str] = []
    # Evaluate every spread sample rather than stopping once a quota fills:
    # `phrase` sentences (higher lexeme ratio) tend to qualify sooner than
    # `phrase_stopword` ones, so breaking early left `phrase` filled entirely
    # from whatever fraction of the book was scanned first. Both pools are
    # built from the full spread, then each is spread again below to pick the
    # final count — spreading twice is what actually spreads the output.
    for sentence in gold_candidates.spread(sentences, _MAX_LOOKUPS):
        ratio = corpus.lexeme_count(sentence, config) / len(sentence.split())
        pool = stopword_pool if ratio <= STOPWORD_RATIO else phrase_pool
        if _unique_to(corpus, book_id, sentence):
            pool.append(sentence)

    phrases = gold_candidates.spread(phrase_pool, wanted.get("phrase", 0))
    stopword_phrases = gold_candidates.spread(
        stopword_pool, wanted.get("phrase_stopword", 0))

    # `term_candidates` sorts by (count, term): rarity first, alphabetically
    # within a tie. Hundreds of terms in a real book share count == 1, so a
    # plain prefix walk that breaks at quota only ever reaches the
    # alphabetically-first hapaxes — the same clustering the phrase/stopword
    # pools above avoid by spreading rather than consuming. The rarity-ordered
    # budget prefix stays (spreading the *whole* term list would trade rarity
    # for coverage), but which of those _MAX_LOOKUPS terms gets tried, and
    # which of the survivors is kept, are both spread instead of walked.
    term_pool: list[str] = []
    for term in gold_candidates.spread(
            gold_candidates.term_candidates(fragments)[:_MAX_LOOKUPS], _MAX_LOOKUPS):
        if _unique_to(corpus, book_id, term):
            term_pool.append(term)
    terms = gold_candidates.spread(term_pool, wanted.get("rare_term", 0))

    return (
        [gold_file.entry("phrase", text, book_id) for text in phrases]
        + [gold_file.entry("phrase_stopword", text, book_id)
           for text in stopword_phrases]
        + [gold_file.entry("rare_term", text, book_id) for text in terms]
    )


def _book_row(book_id: int) -> tuple[str, str]:
    """(title, language) for a book, from the acervo's own table."""
    from infrastructure.persistence.postgres.connection import connect

    with connect() as connection:
        row = connection.execute(
            # `languages` is an array in the schema; the gold file carries the
            # single code the book is written in.
            "SELECT title, coalesce(languages[1], 'en') FROM book WHERE id = %s",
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
