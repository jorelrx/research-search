"""Matching a returned passage against what the gold set expects."""
from __future__ import annotations


def normalise(text: str) -> str:
    """Typographic quotes are an accident of the edition, not of the answer."""
    return text.translate(str.maketrans("’‘“”", "''\"\"")).casefold()


def satisfies(expect: dict, fragment, anchor_books: list[int]) -> bool:
    """Is this the passage the question meant — not merely one that matches.

    The book guard is what `contains` never had. A literal names no book, and
    at nineteen books several of them occur in more than one: `Aristophanes`
    is in 1600, 1656, 1658, 2680 and 57001, while `rt-aristophanes` was
    written about the Apology. Without this, a passage from Meditations scores
    as a hit.

    For `division` and `paths` the guard is redundant — they carry the book
    already, and `anchor_books` was derived from them — so it changes nothing
    there by construction.
    """
    if fragment.book_id not in anchor_books:
        return False
    if "contains" in expect:
        return normalise(expect["contains"]) in normalise(fragment.text)
    if "division" in expect:
        book_id, title = expect["division"]
        return (fragment.book_id == book_id
                and normalise(fragment.division_title) == normalise(title))
    if "paths" in expect:
        return f"{fragment.book_id}:{fragment.path}" in set(expect["paths"])
    raise ValueError(f"unknown expectation: {expect}")


def rank_of_hit(expect: dict, passages, anchor_books: list[int]) -> int | None:
    for position, passage in enumerate(passages, start=1):
        if satisfies(expect, passage.fragment, anchor_books):
            return position
    return None
