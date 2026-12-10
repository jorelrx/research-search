"""The gold set's shape and its validation, without the I/O.

Every `contains` string in the set was copied from an indexable fragment, never
typed. `validate_books` is what stands between a malformed file and a corrupt
score: a duplicated id silently drops a question, a mismatched book id files
questions under the wrong book.
"""
from __future__ import annotations

from dataclasses import dataclass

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
class GoldBook:
    id: int
    title: str
    language: str
    note: str
    queries: tuple[dict, ...]


def validate_books(files: list[tuple[str, str, dict]]) -> dict[int, GoldBook]:
    """`files` are `(directory name, file name, content)` in reading order."""
    books: dict[int, GoldBook] = {}
    where: dict[int, tuple[str, str]] = {}
    seen: dict[str, int] = {}

    for directory, name, payload in files:
        stem = name[:-5] if name.endswith(".json") else name
        if not stem.isdigit():
            raise GoldError(f"{name}: a gold file is named after its book id")
        book_id = int(stem)
        if payload.get("book") != book_id:
            raise GoldError(
                f"{name}: declares book {payload.get('book')!r} but is "
                f"named for {book_id}")
        if book_id in where:
            a_dir, a_name = where[book_id]
            raise GoldError(
                f"book {book_id} has a gold file in {a_dir}/{a_name} and "
                f"{directory}/{name}")
        where[book_id] = (directory, name)
        for query in payload["queries"]:
            if query["kind"] not in KINDS:
                raise GoldError(
                    f"{name}: {query['id']} has unknown kind {query['kind']!r}")
            if query["id"] in seen:
                raise GoldError(
                    f"id {query['id']!r} is used by book {seen[query['id']]} "
                    f"and book {book_id} — the second silently drops the first")
            seen[query["id"]] = book_id
        books[book_id] = GoldBook(
            id=book_id,
            title=payload["title"],
            language=payload["language"],
            note=payload.get("note", ""),
            queries=tuple(payload["queries"]),
        )
    return books
