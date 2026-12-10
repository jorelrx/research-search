"""What a new acervo version inherits from an older one.

The source lists its completed books, each with the origin its `growth_book`
row gave it (`None` when it has none: a book ingested by hand before the
growth loop, or by the user). The plan sorts them: a book the target already
has or has queued is skipped; a book the growth loop brought in keeps that
origin; every other one is ingested plainly.
"""
from __future__ import annotations

from dataclasses import dataclass

# The origins the growth loop itself gives a book; `user` is not one of them.
GROWTH_ORIGINS = ("demand", "citation", "invented")


class UnknownVersion(Exception):
    """The source version has no database on the server."""


@dataclass(frozen=True)
class InheritedBook:
    book_id: int
    # `None`: the source has no `growth_book` row for it.
    origin: str | None


@dataclass(frozen=True)
class InheritancePlan:
    growth: list[InheritedBook]
    plain: list[int]
    skipped: list[int]


def plan_inheritance(source: list[InheritedBook], present: set[int],
                     queued: set[int]) -> InheritancePlan:
    """Sorts the source's books by `book_id` into growth, plain and skipped."""
    growth: list[InheritedBook] = []
    plain: list[int] = []
    skipped: list[int] = []
    for book in sorted(source, key=lambda b: b.book_id):
        if book.book_id in present or book.book_id in queued:
            skipped.append(book.book_id)
        elif book.origin in GROWTH_ORIGINS:
            growth.append(book)
        else:
            plain.append(book.book_id)
    return InheritancePlan(growth=growth, plain=plain, skipped=skipped)
