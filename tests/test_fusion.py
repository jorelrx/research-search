"""RRF fusion tests — pure function over Result lists."""
from __future__ import annotations

from domain.retrieval.result import Result
from domain.retrieval.rrf import _best_per_key, fuse

_K = 60


def _r(book_id: int, path: str, score: float) -> Result:
    return Result(book_id=book_id, path=path, score=score, strategy="dense")


def test_collapse_keeps_first_occurrence():
    results = [_r(1, "a", 0.9), _r(1, "a", 0.8), _r(1, "b", 0.7)]
    collapsed = _best_per_key(results)
    assert [r.key for r in collapsed] == ["1:a", "1:b"]
    assert collapsed[0].score == 0.9


def test_collapse_keeps_order():
    results = [_r(1, "b", 0.9), _r(1, "a", 0.8), _r(1, "b", 0.7)]
    assert [r.key for r in _best_per_key(results)] == ["1:b", "1:a"]


def test_collapse_empty_list():
    assert _best_per_key([]) == []


def test_long_fragment_does_not_win_by_having_more_windows():
    """The parent with 4 ranked windows can't overtake the one that ranked 1st."""
    results = [_r(1, "short", 0.9)] + [_r(1, "long", 0.8) for _ in range(4)]
    fused = fuse({"dense": results}, weights={}, k=_K)
    assert fused[0][0] == "1:short"


def test_fuse_keeps_the_return_shape():
    fused = fuse({"dense": [_r(1, "a", 0.9)]}, weights={}, k=_K)
    key, score, detail = fused[0]
    assert key == "1:a"
    assert score > 0
    assert detail == {"dense": 0.9}


def test_weights_have_no_graph_key() -> None:
    """The graph strategy is gone; a weight for it would be dead config."""
    from infrastructure.config.settings import Settings

    assert "graph" not in Settings().weights
    assert Settings().weights["dense"] == 1.0
    assert Settings().weights["sparse"] == 1.0
