"""tools/calibrate_gaps.py: the real GroupGaps over in-memory stores, read by tema."""
from __future__ import annotations

from calibrate_gaps import CHECK_TEMA, CachedEncoder, measure

ROWS = [
    {"ts": "1", "tema": CHECK_TEMA, "query": "a"},
    {"ts": "2", "tema": CHECK_TEMA, "query": "b"},
    {"ts": "3", "tema": "other", "query": "c"},
    {"ts": "4", "tema": "other", "query": "d"},
]
VECTORS = CachedEncoder({"a": [1.0, 0.0], "b": [0.9, 0.1], "c": [0.0, 1.0], "d": [0.6, 0.8]})


def test_a_high_threshold_keeps_every_query_apart() -> None:
    r = measure(ROWS, VECTORS, 0.999)
    assert (r["gaps"], r["pure_temas"], r["mixed_gaps"], r["check_gaps"]) == (4, 0, 0, 2)


def test_a_middle_threshold_groups_each_tema_alone() -> None:
    r = measure(ROWS, VECTORS, 0.75)
    assert (r["gaps"], r["pure_temas"], r["mixed_gaps"], r["widest"]) == (2, 2, 0, 1)
    assert (r["check_gaps"], r["check_largest"]) == (1, 2)


def test_a_low_threshold_mixes_temas() -> None:
    r = measure(ROWS, VECTORS, 0.0001)
    assert (r["gaps"], r["mixed_gaps"], r["widest"]) == (1, 1, 2)
    assert r["mixes"] == [[CHECK_TEMA, "other"]]
