"""The sample a person reads before resolving concepts for real."""
from __future__ import annotations

from measure_concepts import sample_merges


def _merges(method: str, n: int) -> list[dict]:
    return [{"method": method, "score": 0.9 + i / 1000, "kept": f"k{i}",
             "gone": f"g{i}"} for i in range(n)]


def test_sample_is_per_method_reproducible_and_bounded() -> None:
    merges = _merges("vector", 50) + _merges("judge", 4)
    first = sample_merges(merges, 30, seed=7)
    assert len(first["vector"]) == 30 and len(first["judge"]) == 4
    assert sample_merges(merges, 30, seed=7) == first
    assert [m["score"] for m in first["vector"]] == sorted(
        (m["score"] for m in first["vector"]), reverse=True)
