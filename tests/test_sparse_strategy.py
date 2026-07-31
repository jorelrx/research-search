"""SparseStrategy discards a ranking that carries no lexical information.

A cross-lingual question (Portuguese against an English corpus) shares almost no
token with the corpus, so the sparse scores collapse to ~0 — but the ranking is
still returned and RRF, which only reads positions, lets that noise vote with
full weight. Measured on 2026-07-31: the right chapter fell from position 1
(dense alone) to positions 4-8 (dense fused with the noisy sparse list).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from infrastructure.persistence.qdrant.repositories import sparse_strategy


def _point(path: str, score: float) -> SimpleNamespace:
    return SimpleNamespace(payload={"book_id": 11, "path": path}, score=score)


@pytest.fixture
def fake_qdrant(monkeypatch):
    """Replaces the Qdrant client with one returning the given points."""
    def install(points: list[SimpleNamespace]) -> None:
        stub = SimpleNamespace(
            query_points=lambda **kwargs: SimpleNamespace(points=points))
        monkeypatch.setattr(sparse_strategy, "client", lambda: stub)
    return install


def _query() -> Query:
    return Query(text="a festa do chá maluca", sparse={7: 0.4, 12: 0.2})


def test_noise_ranking_is_discarded(fake_qdrant):
    fake_qdrant([_point("8.f1", 0.004), _point("4.f3", 0.001)])

    assert sparse_strategy.SparseStrategy().execute(_query(), Filters(), 10) == []


def test_informative_ranking_is_kept(fake_qdrant):
    fake_qdrant([_point("8.f1", 0.34), _point("4.f3", 0.09)])

    found = sparse_strategy.SparseStrategy().execute(_query(), Filters(), 10)

    assert [r.path for r in found] == ["8.f1", "4.f3"]


def test_the_floor_can_be_lowered_for_measurement(fake_qdrant):
    """Ablation needs the raw ranking the floor would have hidden."""
    fake_qdrant([_point("8.f1", 0.004), _point("4.f3", 0.001)])

    found = sparse_strategy.SparseStrategy(min_top_score=0.0).execute(
        _query(), Filters(), 10)

    assert [r.path for r in found] == ["8.f1", "4.f3"]


def test_query_without_sparse_vector_asks_nothing(fake_qdrant):
    fake_qdrant([_point("8.f1", 0.9)])

    assert sparse_strategy.SparseStrategy().execute(
        Query(text="x"), Filters(), 10) == []
