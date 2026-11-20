"""Window hits in, fragment edges out.

Three rules, and every one of them was a bug waiting to happen: the same pair
of fragments can be hit through many window combinations (keep the best), the
same pair arrives from both directions (keep one, oriented), and a hit inside
one book is not an echo at all.
"""
from __future__ import annotations

from domain.thoughts.echo import Echo, WindowHit, aggregate, book_of


def test_book_of_reads_the_key_prefix():
    assert book_of("2680:2.1.p3") == 2680


def test_best_window_score_wins_for_a_fragment_pair():
    hits = [
        WindowHit("11:1.p1", "84:2.p9", 0.81),
        WindowHit("11:1.p1", "84:2.p9", 0.93),
        WindowHit("11:1.p1", "84:2.p9", 0.85),
    ]
    assert aggregate(hits) == [Echo("11:1.p1", "84:2.p9", 0.93)]


def test_symmetric_pair_collapses_and_orients_by_lower_book_id():
    hits = [
        WindowHit("84:2.p9", "11:1.p1", 0.90),
        WindowHit("11:1.p1", "84:2.p9", 0.88),
    ]
    assert aggregate(hits) == [Echo("11:1.p1", "84:2.p9", 0.90)]


def test_same_book_hit_is_not_an_echo():
    assert aggregate([WindowHit("11:1.p1", "11:4.p2", 0.99)]) == []


def test_result_is_deterministic_and_sorted_by_score_desc():
    hits = [
        WindowHit("11:1.p1", "84:2.p9", 0.70),
        WindowHit("11:1.p2", "84:2.p9", 0.95),
        WindowHit("11:1.p3", "84:2.p9", 0.95),
    ]
    assert aggregate(hits) == [
        Echo("11:1.p2", "84:2.p9", 0.95),
        Echo("11:1.p3", "84:2.p9", 0.95),
        Echo("11:1.p1", "84:2.p9", 0.70),
    ]


def test_empty_input_gives_empty_output():
    assert aggregate([]) == []
