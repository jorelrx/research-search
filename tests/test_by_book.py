"""What the per-book report is allowed to claim.

Two decisions live here and nowhere else. First, a question belongs to the file
it is in, never to `anchor_books` — otherwise a question anchored to two books
would count twice and the per-book counts would not sum to the total. Second,
the report carries absolute counts, not only percentages: a book with 12
questions has a standard error near 14pp, and a bare percentage invites reading
noise as signal.
"""
from __future__ import annotations

import by_book


def test_coverage_splits_the_three_sets() -> None:
    result = by_book.coverage(ingested={11, 1656, 2680}, covered={11, 1656, 9999})

    assert result.measured == [11, 1656]
    assert result.uncovered == [2680]
    assert result.orphaned == [9999]


def test_coverage_sorts_every_set() -> None:
    result = by_book.coverage(ingested={2680, 11, 84}, covered=set())

    assert result.uncovered == [11, 84, 2680]


def test_score_counts_hits_rather_than_only_rates() -> None:
    ranks = {"a": 1, "b": 1, "c": 3, "d": 7, "e": None}

    result = by_book.score(["a", "b", "c", "d", "e"], ranks)

    assert result.n == 5
    assert result.top1 == 2
    assert result.top3 == 3
    assert result.recall == 4
    assert round(result.mrr, 3) == round((1 + 1 + 1 / 3 + 1 / 7) / 5, 3)


def test_score_of_a_book_with_no_questions_is_empty_not_a_crash() -> None:
    result = by_book.score([], {})

    assert result.n == 0
    assert result.mrr == 0.0


def test_score_ignores_ranks_belonging_to_other_books() -> None:
    """`ranks` is the whole run; a book scores only its own questions."""
    ranks = {"mine": 1, "theirs": 1}

    assert by_book.score(["mine"], ranks).n == 1
