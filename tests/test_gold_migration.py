"""The migration from one file to one-file-per-book changed no question.

`tools/evaluate.py` caches a captured ranking under `id` + `question`, and
every measurement in `docs/medicoes/` was taken against these exact 85. A
question whose text drifted during the split would invalidate its cache
entry silently and stop being comparable with everything already measured.

Order is deliberately not compared: the loader sorts by book id, the old file
did not, and nothing downstream depends on the order (the cache is keyed by
id, and `evaluate.py` only prints a running index).

Scoped to the 85, not to the whole set. `baseline: true` marks those and only
those, so a book authored later adds questions without touching what these
tests witness — which is the point of the split: the gold set is meant to grow
one book at a time.
"""
from __future__ import annotations

import json
from pathlib import Path

import gold

FROZEN = Path(__file__).resolve().parents[1] / "tests" / "gold" / "_frozen_85.json"


def test_every_question_survived_the_split_unchanged() -> None:
    before = {q["id"]: q for q in json.loads(
        FROZEN.read_text(encoding="utf-8"))["queries"]}

    after = {q["id"]: q for q in gold.load_all() if q.get("baseline")}

    assert after == before


def test_the_count_is_still_eighty_five() -> None:
    assert len([q for q in gold.load_all() if q.get("baseline")]) == 85


def test_the_four_books_are_covered() -> None:
    baseline = {q["id"] for q in gold.load_all() if q.get("baseline")}
    books = {book_id for book_id, book in gold.load_by_book().items()
             if any(q["id"] in baseline for q in book.queries)}

    assert books == {11, 1656, 22622, 55752}


def test_each_question_lives_in_the_book_its_anchor_names() -> None:
    """The split was mechanical because every one of the 85 anchors exactly one
    book. This pins that, so a future question with two anchors has to be
    filed deliberately rather than by accident."""
    for book_id, book in gold.load_by_book().items():
        for query in book.queries:
            assert query["anchor_books"] == [book_id], query["id"]
