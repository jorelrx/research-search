"""Cross-encoder rerank on top of the fused ranking.

RRF orders by agreement between rankings; it never reads the question and the
text together. Both failures measured on 2026-07-31 had the right passage
already inside top-8 (recall@8 = 100%) and merely misplaced — which is the
case a cross-encoder is for.

The reranker therefore has to see MORE candidates than the reader will get,
and run before the cut. Everything here is about that ordering.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from application.retrieval.search_acervo import SearchAcervo
from domain.chunking.fragment import Fragment
from domain.retrieval.filters import Filters
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.query import Query
from domain.retrieval.result import Result


class _Strategy:
    """Returns a fixed ranking; `paths` is the fused order the reranker gets."""

    name = "dense"

    def __init__(self, paths: list[str]):
        self._paths = paths

    def execute(self, query, filters, limit):
        return [Result(book_id=11, path=p, score=1.0 - i / 100, strategy=self.name)
                for i, p in enumerate(self._paths)]


class _Hydrator:
    def hydrate(self, keys):
        return {
            key: HydratedFragment(
                fragment=Fragment(book_id=11, path=key.split(":")[1],
                                  work_key="alice|carroll", global_order=0,
                                  text=f"text of {key.split(':')[1]}",
                                  indexed_text=""),
                book_title="Alice", author_names=["Carroll"], url="http://x",
            )
            for key in keys
        }


class _NoNeighbours:
    def expand(self, passages):
        return None


@dataclass
class _Reranker:
    """Scores by a lookup on the passage text; unknown text scores 0."""
    by_path: dict[str, float]

    def score(self, question: str, texts: list[str]) -> list[float]:
        return [self.by_path.get(t.replace("text of ", ""), 0.0) for t in texts]


class _BrokenReranker:
    def score(self, question, texts):
        raise RuntimeError("model failed to load")


def _search(fused: list[str], reranker=None, top=3, candidates=8,
            floor=0.05) -> SearchAcervo:
    return SearchAcervo(
        strategies=[_Strategy(fused)],
        prepare_query=lambda question: Query(text=question),
        hydrator=_Hydrator(),
        neighborhood=_NoNeighbours(),
        weights={"dense": 1.0}, rrf_k=60, strategy_limit=50,
        strategy_timeout=5, default_top=top,
        reranker=reranker, rerank_candidates=candidates,
        rerank_min_top_score=floor,
    )


def test_without_a_reranker_the_fused_order_survives():
    search = _search(["a", "b", "c"])

    passages, _, _ = search("question", Filters())

    assert [p.fragment.path for p in passages] == ["a", "b", "c"]


def test_reranker_reorders_the_passages():
    search = _search(["a", "b", "c"],
                     reranker=_Reranker({"a": 0.1, "b": 0.2, "c": 0.9}))

    passages, _, _ = search("question", Filters())

    assert [p.fragment.path for p in passages] == ["c", "b", "a"]


def test_a_passage_below_the_cut_can_be_promoted_by_the_reranker():
    """The whole point: rerank sees `rerank_candidates`, not `top`."""
    search = _search(["a", "b", "c", "d"],
                     reranker=_Reranker({"d": 0.9}), top=2, candidates=4)

    passages, _, _ = search("question", Filters())

    assert [p.fragment.path for p in passages][0] == "d"
    assert len(passages) == 2


def test_reranker_never_sees_more_than_its_budget():
    seen: list[int] = []

    class _Counting:
        def score(self, question, texts):
            seen.append(len(texts))
            return [0.0] * len(texts)

    search = _search(["a", "b", "c", "d"], reranker=_Counting(),
                     top=2, candidates=3)
    search("question", Filters())

    assert seen == [3]


def test_a_broken_reranker_degrades_to_the_fused_order():
    search = _search(["a", "b", "c"], reranker=_BrokenReranker())

    passages, _, warnings = search("question", Filters())

    assert [p.fragment.path for p in passages] == ["a", "b", "c"]
    assert any("rerank" in w for w in warnings)


def test_the_rerank_score_is_kept_for_explain():
    search = _search(["a", "b"], reranker=_Reranker({"a": 0.25, "b": 0.75}))

    passages, _, _ = search("question", Filters())

    assert passages[0].rerank_score == pytest.approx(0.75)


def test_uniformly_low_scores_keep_the_fused_order():
    """Measured on the cross-lingual question: every passage scored ~0.0004.

    A cross-encoder that finds nothing relevant still returns an order, and
    that order is noise — the same trap the sparse ranking sprang before its
    floor existed.
    """
    search = _search(["a", "b", "c"],
                     reranker=_Reranker({"a": 0.0004, "b": 0.0002, "c": 0.0003}))

    passages, _, warnings = search("question", Filters())

    assert [p.fragment.path for p in passages] == ["a", "b", "c"]
    assert any("rerank" in w for w in warnings)


def test_low_scores_are_still_reported():
    """Keeping the order is a judgement; hiding the evidence would not be."""
    search = _search(["a", "b"], reranker=_Reranker({"a": 0.0004, "b": 0.0002}))

    passages, _, _ = search("question", Filters())

    assert passages[0].rerank_score == pytest.approx(0.0004)


def test_one_confident_score_is_enough_to_reorder():
    search = _search(["a", "b"], reranker=_Reranker({"a": 0.001, "b": 0.6}))

    passages, _, _ = search("question", Filters())

    assert [p.fragment.path for p in passages] == ["b", "a"]


def test_passages_carry_no_rerank_score_when_reranking_is_off():
    search = _search(["a", "b"])

    passages, _, _ = search("question", Filters())

    assert passages[0].rerank_score is None
