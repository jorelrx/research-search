"""Vector strategies must be able to read a collection other than production's.

Measuring what window size does to retrieval means indexing the same corpus
several times over, each time under a different slicing policy, and asking the
gold set against each. That only works if a strategy can be pointed at a
throwaway collection — otherwise the experiment has to overwrite the real one,
which makes a failed run destructive and a concurrent search wrong.

Default stays `settings().fragments_collection`, so nothing at the call sites
changes.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from infrastructure.persistence.qdrant.repositories import dense_strategy, sparse_strategy


@pytest.fixture
def spy_qdrant(monkeypatch):
    """Captures the collection each strategy asks for."""
    asked: list[str] = []

    def fake_client():
        def query_points(collection_name, **_):
            asked.append(collection_name)
            return SimpleNamespace(points=[])
        return SimpleNamespace(query_points=query_points)

    monkeypatch.setattr(dense_strategy, "client", fake_client)
    monkeypatch.setattr(sparse_strategy, "client", fake_client)
    return asked


def _dense_query():
    return Query(text="who stole the tarts", dense=[0.1] * 8)


def _sparse_query():
    return Query(text="who stole the tarts", sparse={7: 0.9})


def test_dense_reads_the_configured_collection_by_default(spy_qdrant):
    dense_strategy.DenseStrategy().execute(_dense_query(), Filters(), 10)

    from infrastructure.config.settings import settings
    assert spy_qdrant == [settings().fragments_collection]


def test_dense_reads_the_collection_it_was_given(spy_qdrant):
    dense_strategy.DenseStrategy(collection="experiment_w100").execute(
        _dense_query(), Filters(), 10)

    assert spy_qdrant == ["experiment_w100"]


def test_sparse_reads_the_configured_collection_by_default(spy_qdrant):
    sparse_strategy.SparseStrategy().execute(_sparse_query(), Filters(), 10)

    from infrastructure.config.settings import settings
    assert spy_qdrant == [settings().fragments_collection]


def test_sparse_reads_the_collection_it_was_given(spy_qdrant):
    sparse_strategy.SparseStrategy(collection="experiment_w100").execute(
        _sparse_query(), Filters(), 10)

    assert spy_qdrant == ["experiment_w100"]


def test_the_sparse_floor_still_works_when_a_collection_is_given(spy_qdrant):
    """The two constructor arguments are independent."""
    strategy = sparse_strategy.SparseStrategy(min_top_score=0.0,
                                              collection="experiment_w100")

    assert strategy.min_top_score == 0.0
