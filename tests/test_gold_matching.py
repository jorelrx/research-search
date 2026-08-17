"""`satisfies()` must answer "is this the passage the question meant", not
"does this passage contain the string".

A `contains` expectation names no book. With four books a reasonably long
literal was unique in practice, so the distinction cost nothing. It stopped
being free at nineteen: `Aristophanes` now occurs in 1600, 1656, 1658, 2680 and
57001, and `rt-aristophanes` was written about the Apology. Without the book
check the harness scores a passage from Meditations as a hit and the ablation
reports a number nobody can act on.

`anchor_books` is the fix, and it is present on every question — derived from
the expectation for `division`/`paths`, and from which of the four original
books held the literal for `contains`. The guard is therefore provably a no-op
for the structural expectations, which already carried the book, and changes
only the literal ones.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from evaluate import rank_of_hit, satisfies


def _fragment(book_id: int, text: str = "", division_title: str = "", path: str = "f1"):
    return SimpleNamespace(
        book_id=book_id, text=text, division_title=division_title, path=path)


def _passage(fragment):
    return SimpleNamespace(fragment=fragment)


# --------------------------------------------------------------------------
# contains — the expectation that names no book
# --------------------------------------------------------------------------

def test_contains_counts_inside_the_anchored_book() -> None:
    expect = {"contains": "Aristophanes"}
    fragment = _fragment(1656, text="the comedy of Aristophanes was performed")

    assert satisfies(expect, fragment, anchor_books=[1656])


def test_contains_does_not_count_outside_the_anchored_book() -> None:
    """The same literal in another book is another book's passage."""
    expect = {"contains": "Aristophanes"}
    fragment = _fragment(2680, text="as Aristophanes has it, the clouds")

    assert not satisfies(expect, fragment, anchor_books=[1656])


def test_contains_still_normalises_typographic_quotes() -> None:
    expect = {"contains": "We're all mad here"}
    fragment = _fragment(11, text="“We’re all mad here,” said the Cat")

    assert satisfies(expect, fragment, anchor_books=[11])


# --------------------------------------------------------------------------
# division and paths — already carried the book, must not change
# --------------------------------------------------------------------------

def test_division_still_requires_its_own_book() -> None:
    expect = {"division": [55752, "O aggregado"]}

    assert satisfies(expect, _fragment(55752, division_title="O aggregado"),
                     anchor_books=[55752])
    assert not satisfies(expect, _fragment(22622, division_title="O aggregado"),
                         anchor_books=[55752])


def test_paths_still_match_by_key() -> None:
    expect = {"paths": ["1656:2.f3"]}

    assert satisfies(expect, _fragment(1656, path="2.f3"), anchor_books=[1656])
    assert not satisfies(expect, _fragment(1656, path="2.f4"), anchor_books=[1656])


def test_an_unknown_expectation_is_still_a_hard_error() -> None:
    with pytest.raises(ValueError):
        satisfies({"vibes": "good"}, _fragment(11), anchor_books=[11])


# --------------------------------------------------------------------------
# the rank is what the ablation actually records
# --------------------------------------------------------------------------

def test_rank_skips_a_wrong_book_hit_and_finds_the_real_one() -> None:
    """This is the inflation the guard removes: rank 1 was another book."""
    expect = {"contains": "Aristophanes"}
    passages = [
        _passage(_fragment(2680, text="as Aristophanes has it")),
        _passage(_fragment(1656, text="Aristophanes the comic poet")),
    ]

    assert rank_of_hit(expect, passages, anchor_books=[1656]) == 2


def test_rank_is_none_when_only_other_books_match() -> None:
    expect = {"contains": "Aristophanes"}
    passages = [_passage(_fragment(2680, text="as Aristophanes has it"))]

    assert rank_of_hit(expect, passages, anchor_books=[1656]) is None
