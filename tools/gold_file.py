"""Building one gold entry, and merging entries into a book's file.

The merge is additive and never edits what is already there: a hand-written
question is the product of a person reading the book, and nothing generated has
standing to change it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from shared.utils.text import slug                      # noqa: E402

# The prefixes the hand-written files already use (2680, 22622, 55752).
PREFIXES = {"phrase": "ph", "phrase_stopword": "st", "rare_term": "rt"}

# Enough of the text to tell two ids apart, short enough to read in a diff.
_SLUG_WORDS = 4


def entry(kind: str, text: str, book_id: int) -> dict:
    """One gold question. `question` IS the expectation, as in all 49
    hand-written questions of these three kinds."""
    tail = slug(" ".join(text.split()[:_SLUG_WORDS]))
    return {
        "id": f"{PREFIXES[kind]}-{book_id}-{tail}",
        "kind": kind,
        "question": text,
        "expect": {"contains": text},
        "anchor_books": [book_id],
        "source": "generated",
    }


def empty(book_id: int, title: str, language: str) -> dict:
    """The skeleton for a book with no gold file yet."""
    return {"book": book_id, "title": title, "language": language, "queries": []}


def merge(existing: dict, new_entries: list[dict]) -> tuple[dict, list[dict]]:
    """Returns (file with the new entries appended, the entries actually added).

    A candidate is dropped when its id or its literal is already present — by
    hand or from an earlier run. Running twice over the same book adds nothing
    the second time, which matters because a duplicate id makes
    `tools/gold.py::load_by_book` raise GoldError on the whole directory.
    """
    queries = list(existing.get("queries", []))
    ids = {query["id"] for query in queries}
    literals = {query["expect"]["contains"] for query in queries
                if "contains" in query.get("expect", {})}

    added: list[dict] = []
    for candidate in new_entries:
        literal = candidate["expect"]["contains"]
        if candidate["id"] in ids or literal in literals:
            continue
        ids.add(candidate["id"])
        literals.add(literal)
        queries.append(candidate)
        added.append(candidate)

    return {**existing, "queries": queries}, added
