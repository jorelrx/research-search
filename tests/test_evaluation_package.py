"""`application/evaluation`: what the harness scripts and the tune job share.

Matching, capture, replay, metrics and degradation moved here from
`tools/evaluate.py` so that a job — not only a script — can measure a search
configuration. `tests/test_evaluation_facades.py` proves the scripts did not
change; these tests pin the package's own contract.
"""
from __future__ import annotations

import pytest

from application.evaluation.metrics import degradation, degradation_pairs
from application.evaluation.replay import (
    CachingHydrator, ReplayDefaults, capture, replay_search,
)
from domain.chunking.fragment import Fragment
from domain.retrieval.filters import Filters
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.query import Query
from domain.retrieval.result import Result

DEFAULTS = ReplayDefaults(weights={"dense": 1.0, "sparse": 1.0, "lexical": 1.2}, rrf_k=60,
                          strategy_limit=150, strategy_timeout=5, default_top=8,
                          rerank_candidates=12, rerank_min_top_score=0.05,
                          sparse_min_top_score=0.05)


def _hydrated(key: str) -> HydratedFragment:
    return HydratedFragment(
        fragment=Fragment(book_id=11, path=key.split(":")[1], work_key=f"w|{key}",
                          global_order=0, text=f"<{key.split(':')[1][1:]}>",
                          division_title="D"),
        book_title="B", author_names=["A"], url="u")


class _Hydrator:      # fragment text "<j>" for path "pj", one work per key
    def hydrate(self, keys):
        return {k: _hydrated(k) for k in keys}


class _CountingHydrator:
    def __init__(self):
        self.asked: list[list[str]] = []

    def hydrate(self, keys):
        self.asked.append(list(keys))
        return {k: _hydrated(k) for k in keys}


class _FixedStrategy:
    def __init__(self, name, rows):
        self.name = name
        self._rows = rows

    def execute(self, query, filters, limit):
        return [Result(book_id=b, path=p, score=s, strategy=self.name)
                for b, p, s in self._rows[:limit]]


def test_degradation_lists_a_top1_lost_by_a_bigger_config():
    results = {"dense": {"a": 1, "b": 2}, "dense+lexical": {"a": 3, "b": 1}}
    configs = [{"name": "dense", "strategies": ["dense"]},
               {"name": "dense+lexical", "strategies": ["dense", "lexical"]}]
    assert degradation(results, configs) == [("dense", "dense+lexical", "a", 3)]


def test_declared_pairs_follow_adds_to_and_weaker_than():
    configs = [{"name": "x", "strategies": ["dense"]},
               {"name": "x+r", "strategies": ["dense"], "adds_to": "x"},
               {"name": "x nf", "strategies": ["dense"], "weaker_than": "x"}]
    assert degradation_pairs(configs) == [("x", "x+r"), ("x nf", "x")]


def test_capture_calls_back_and_keeps_rows_as_lists():
    seen = []
    out = capture([("q1", "text")], [_FixedStrategy("dense", [(11, "p", 0.5)])],
                  lambda q: Query(text=q), on_question=lambda i, n, qid: seen.append((i, n, qid)))
    assert out == {"q1": {"dense": [[11, "p", 0.5]]}} and seen == [(1, 1, "q1")]


def test_replay_drops_a_sparse_ranking_below_the_floor():
    search = replay_search({"sparse": [[11, "p0", 0.01]], "dense": [[11, "p1", 0.9]]},
                           ["dense", "sparse"], DEFAULTS, _Hydrator(), sparse_floor=0.05)
    passages, _, _ = search("q", Filters())
    assert [p.fragment.path for p in passages] == ["p1"]


def test_caching_hydrator_asks_each_key_once():
    inner = _CountingHydrator()
    h = CachingHydrator(inner)
    h.hydrate(["11:a", "11:b"]); h.hydrate(["11:b", "11:c"])
    assert inner.asked == [["11:a", "11:b"], ["11:c"]]


class _FlakyHydrator:
    """Raises on its first call, then answers like `_CountingHydrator`."""

    def __init__(self):
        self.asked: list[list[str]] = []

    def hydrate(self, keys):
        self.asked.append(list(keys))
        if len(self.asked) == 1:
            raise RuntimeError("postgres is down")
        return {k: _hydrated(k) for k in keys}


def test_caching_hydrator_asks_again_for_keys_a_failed_call_left_unhydrated():
    inner = _FlakyHydrator()
    h = CachingHydrator(inner)
    with pytest.raises(RuntimeError):
        h.hydrate(["11:a", "11:b"])
    assert set(h.hydrate(["11:a", "11:b"])) == {"11:a", "11:b"}
    assert inner.asked == [["11:a", "11:b"], ["11:a", "11:b"]]
