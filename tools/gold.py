"""The gold set on disk: one file per book, under `tests/gold/books/`.

Every `contains` string in the set was copied from an indexable fragment, never
typed. Comparison normalises typographic quotes, so `We're` matches the corpus
`We’re`. `division` expectations name a chapter, which survives re-chunking;
`paths` are used where a book's divisions are too coarse to discriminate.

History: the first 48 queries (books 11 and 1656) keep the ids and wording they
had when the corpus was English-only, so ranks stay comparable across the two
ingestions. `thematic_en`/`thematic_pt` were renamed `thematic_native`/
`thematic_cross`: with books in both languages, what matters is whether the
question's language matches the target book's, not which language it happens to
be.

Why a directory rather than one file: coverage becomes a property of what
exists instead of a list somebody has to remember to update. `covered_books()`
is what lets a report name the ingested books nothing is measuring.

The books the growth loop brought in have their generated gold in a second
directory, per acervo version (`settings().growth_gold_dir`), outside the
repository; without an explicit `directory` both are read.
"""
from __future__ import annotations

from pathlib import Path

from domain.evaluation.gold import KINDS, GoldBook, GoldError
from infrastructure.config.settings import settings
from infrastructure.evaluation.gold_files import load_gold

ROOT = Path(__file__).resolve().parents[1]
BOOKS = ROOT / "tests" / "gold" / "books"

Book = GoldBook


def load_by_book(directory: Path | None = None) -> dict[int, Book]:
    """Every book file, keyed by book id, validated.

    `directory` given: that directory alone. Without it, the hand-written
    `BOOKS` plus the growth books' directory of this acervo version, when it
    exists.
    """
    if directory is not None:
        return load_gold([directory])
    return load_gold([BOOKS], (settings().growth_gold_dir,))


def load_all(directory: Path | None = None) -> list[dict]:
    """Every question, ordered by book id and then by position in its file."""
    books = load_by_book(directory)
    return [query for book_id in sorted(books) for query in books[book_id].queries]


def load_required(directory: Path | None = None) -> list[dict]:
    """Evaluation must never report success over an empty gold set."""
    queries = load_all(directory)
    if not queries:
        raise GoldError(f"gold directory contains no questions: {directory or BOOKS}")
    return queries


def covered(books: dict[int, Book]) -> set[int]:
    """Every book with at least one question, from an already-loaded mapping.

    A gold file that exists but holds an empty `queries` list — a placeholder
    left mid-authoring — does not count. Otherwise the stub reads as covered:
    it is excluded from `uncovered` (there is a file) and from `measured`
    (there is nothing to score), so the book appears in no report section and
    no header count. Treating it as if the file were absent makes it behave
    like the work-queue entry it actually is.
    """
    return {book_id for book_id, book in books.items() if book.queries}


def covered_books(directory: Path | None = None) -> set[int]:
    return covered(load_by_book(directory))
