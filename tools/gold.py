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
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOKS = ROOT / "tests" / "gold" / "books"

KINDS: dict[str, str] = {
    "phrase": "an exact string from the corpus",
    "phrase_stopword": "an exact string a stopword filter would gut",
    "rare_term": "a single low-frequency token",
    "spelling_drift": (
        "asked in today's orthography against a corpus printed in the old one "
        "— the modern form does NOT occur in any fragment"
    ),
    "thematic_native": (
        "asked about meaning, in the language the target book is written in"
    ),
    "thematic_cross": "asked about meaning, in the other language",
}


class GoldError(ValueError):
    """The gold set on disk is malformed in a way that would corrupt a score."""


@dataclass(frozen=True)
class Book:
    id: int
    title: str
    language: str
    note: str
    queries: tuple[dict, ...]


def load_by_book(directory: Path = BOOKS) -> dict[int, Book]:
    """Every book file, keyed by book id, validated."""
    if not directory.is_dir():
        raise GoldError(f"gold directory does not exist: {directory}")
    books: dict[int, Book] = {}
    seen: dict[str, int] = {}

    for path in sorted(directory.glob("*.json")):
        if not path.stem.isdigit():
            raise GoldError(
                f"{path.name}: a gold file is named after its book id")
        book_id = int(path.stem)
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("book") != book_id:
            raise GoldError(
                f"{path.name}: declares book {payload.get('book')!r} but is "
                f"named for {book_id}")
        for query in payload["queries"]:
            if query["kind"] not in KINDS:
                raise GoldError(
                    f"{path.name}: {query['id']} has unknown kind "
                    f"{query['kind']!r}")
            if query["id"] in seen:
                raise GoldError(
                    f"id {query['id']!r} is used by book {seen[query['id']]} "
                    f"and book {book_id} — the second silently drops the first")
            seen[query["id"]] = book_id
        books[book_id] = Book(
            id=book_id,
            title=payload["title"],
            language=payload["language"],
            note=payload.get("note", ""),
            queries=tuple(payload["queries"]),
        )
    return books


def load_all(directory: Path = BOOKS) -> list[dict]:
    """Every question, ordered by book id and then by position in its file."""
    books = load_by_book(directory)
    return [query for book_id in sorted(books) for query in books[book_id].queries]


def load_required(directory: Path = BOOKS) -> list[dict]:
    """Evaluation must never report success over an empty gold set."""
    queries = load_all(directory)
    if not queries:
        raise GoldError(f"gold directory contains no questions: {directory}")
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


def covered_books(directory: Path = BOOKS) -> set[int]:
    return covered(load_by_book(directory))
