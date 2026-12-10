"""The two retrieval paths through the mind (spec 6.3, B1 `concept`, B2 `claim`)."""
from __future__ import annotations

import pytest

from application.retrieval.mind_strategies import (
    ClaimStrategy, ConceptStrategy, reading_key,
)
from domain.annotation.concept_search import EmptyConceptQuery
from domain.retrieval.filters import Filters
from domain.retrieval.query import Query


def _claim(cid: int, path: str) -> dict:
    return {"id": cid, "path": path, "text_pt": "t", "stance": "asserts",
            "speaker": "author", "speaker_name": "", "quote": "q"}


class FakeConcepts:
    """`find_concepts` + `positions`, recording the calls."""

    def __init__(self, found: list[dict], groups: dict[int, list[dict]]):
        self.found = found
        self.groups = groups
        self.calls: list = []

    def find(self, q: str, limit: int, dense=None):
        self.calls.append(("find", q, limit) if dense is None else ("find", q, limit, dense))
        return self.found, list(self.warnings)

    warnings: tuple = ()

    def positions(self, concept_id: int, limit: int, book_ids=None):
        if book_ids is None:
            self.calls.append(("positions", concept_id, limit))
            return self.groups.get(concept_id, [])
        self.calls.append(("positions", concept_id, limit, book_ids))
        # What the SQL does: the filter applies before the limit.
        return [g for g in self.groups.get(concept_id, []) if g["book_id"] in book_ids]


def _strategy(fake: FakeConcepts) -> ConceptStrategy:
    return ConceptStrategy(find_concepts=fake.find, positions=fake.positions)


def test_reading_key_orders_paths_naturally():
    paths = ["2.10.p1", "2.2.p10", "2.2.p9", "10.p1", "2.2.p9a", "1"]
    assert sorted(paths, key=reading_key) == [
        "1", "2.2.p9", "2.2.p9a", "2.2.p10", "2.10.p1", "10.p1"]


def test_concept_score_is_concept_score_times_claims_summed_over_concepts():
    fake = FakeConcepts(
        found=[{"id": 1, "score": 1.0}, {"id": 2, "score": 0.5}],
        groups={
            # Two groups (two holders) of the same book share a fragment.
            1: [{"author": "A", "book_id": 10, "title": "T",
                 "claims": [_claim(1, "1.p1"), _claim(2, "1.p1")]},
                {"author": "B", "book_id": 10, "title": "T",
                 "claims": [_claim(3, "1.p1"), _claim(4, "1.p2")]}],
            2: [{"author": "A", "book_id": 10, "title": "T",
                 "claims": [_claim(5, "1.p2"), _claim(6, "1.p2"), _claim(7, "1.p2"),
                            _claim(8, "1.p2"), _claim(9, "1.p2")]},
                {"author": "C", "book_id": 20, "title": "U",
                 "claims": [_claim(10, "3.p1")]}],
        })
    results = _strategy(fake).execute(Query(text="free will"), Filters(), 10)
    # 1.p1: 1.0 x 3 = 3.0; 1.p2: 1.0 x 1 + 0.5 x 5 = 3.5; 20:3.p1: 0.5 x 1
    assert [(r.book_id, r.path, r.score) for r in results] == [
        (10, "1.p2", 3.5), (10, "1.p1", 3.0), (20, "3.p1", 0.5)]
    assert {r.strategy for r in results} == {"concept"}
    assert fake.calls == [("find", "free will", 3), ("positions", 1, 500),
                          ("positions", 2, 500)]


def test_concept_ties_break_by_reading_order():
    fake = FakeConcepts(
        found=[{"id": 1, "score": 0.8}],
        groups={1: [{"author": "A", "book_id": 20, "title": "U",
                     "claims": [_claim(1, "1.p1")]},
                    {"author": "A", "book_id": 10, "title": "T",
                     "claims": [_claim(2, "2.10.p1"), _claim(3, "2.2.p1")]}]})
    results = _strategy(fake).execute(Query(text="x"), Filters(), 10)
    assert [(r.book_id, r.path) for r in results] == [
        (10, "2.2.p1"), (10, "2.10.p1"), (20, "1.p1")]


def test_concept_respects_the_book_filter_and_the_limit():
    fake = FakeConcepts(
        found=[{"id": 1, "score": 1.0}],
        groups={1: [{"author": "A", "book_id": 10, "title": "T",
                     "claims": [_claim(1, "1.p1"), _claim(2, "1.p2"), _claim(3, "1.p3")]},
                    {"author": "A", "book_id": 20, "title": "U",
                     "claims": [_claim(4, "1.p1"), _claim(5, "1.p1")]}]})
    strategy = _strategy(fake)
    only_10 = strategy.execute(Query(text="x"), Filters(books=[10]), 10)
    assert [(r.book_id, r.path) for r in only_10] == [(10, "1.p1"), (10, "1.p2"),
                                                      (10, "1.p3")]
    # The book filter reaches `positions` (its SQL), before the 500-claim limit.
    assert ("positions", 1, 500, [10]) in fake.calls
    capped = strategy.execute(Query(text="x"), Filters(), 2)
    assert [(r.book_id, r.path) for r in capped] == [(20, "1.p1"), (10, "1.p1")]


def test_concept_query_without_letters_finds_nothing():
    def find(q, limit):
        raise EmptyConceptQuery(q)
    strategy = ConceptStrategy(find_concepts=find, positions=lambda *_: pytest.fail())
    assert strategy.execute(Query(text="?!"), Filters(), 10) == []


def test_concept_reuses_the_dense_vector_the_query_carries():
    fake = FakeConcepts(found=[], groups={})
    _strategy(fake).execute(Query(text="x", dense=[0.5, 0.25]), Filters(), 10)
    assert fake.calls == [("find", "x", 3, [0.5, 0.25])]


def test_concept_warnings_with_nothing_found_raise_for_the_search_to_record():
    fake = FakeConcepts(found=[], groups={})
    fake.warnings = ("concepts: vector search unavailable: boom",)
    with pytest.raises(RuntimeError, match="vector search unavailable: boom"):
        _strategy(fake).execute(Query(text="x"), Filters(), 10)


def test_concept_warnings_with_concepts_found_keep_the_result(caplog):
    fake = FakeConcepts(found=[{"id": 1, "score": 1.0}],
                        groups={1: [{"author": "A", "book_id": 10, "title": "T",
                                     "claims": [_claim(1, "1.p1")]}]})
    fake.warnings = ("concepts: vector search unavailable: boom",)
    with caplog.at_level("WARNING"):
        results = _strategy(fake).execute(Query(text="x"), Filters(), 10)
    assert [(r.book_id, r.path) for r in results] == [(10, "1.p1")]
    assert "vector search unavailable: boom" in caplog.text


def test_concept_without_concepts_finds_nothing():
    fake = FakeConcepts(found=[], groups={})
    assert _strategy(fake).execute(Query(text="x"), Filters(), 10) == []
    assert fake.calls == [("find", "x", 3)]


class FakeIndex:
    def __init__(self, hits):
        self.hits = hits
        self.calls: list = []

    def nearest(self, dense, limit, book_ids):
        self.calls.append((list(dense), limit, book_ids))
        return list(self.hits)


def test_claim_score_is_the_best_cosine_of_the_fragment():
    index = FakeIndex([(10, "1.p1", 0.70), (10, "1.p2", 0.82), (10, "1.p1", 0.90),
                       (20, "2.p1", 0.82), (10, "1.p2", 0.60)])
    results = ClaimStrategy(index).execute(Query(text="q", dense=[0.1, 0.2]), Filters(), 10)
    assert [(r.book_id, r.path, r.score) for r in results] == [
        (10, "1.p1", 0.90), (10, "1.p2", 0.82), (20, "2.p1", 0.82)]
    assert {r.strategy for r in results} == {"claim"}
    assert index.calls == [([0.1, 0.2], 64, None)]


def test_claim_passes_the_book_filter_and_caps_at_the_limit():
    index = FakeIndex([(10, "1.p1", 0.9), (10, "1.p2", 0.8), (10, "1.p3", 0.7)])
    results = ClaimStrategy(index).execute(
        Query(text="q", dense=[1.0]), Filters(books=[10, 11]), 2)
    assert [r.path for r in results] == ["1.p1", "1.p2"]
    assert index.calls[0][2] == [10, 11]


def test_claim_without_a_dense_vector_finds_nothing():
    index = FakeIndex([(10, "1.p1", 0.9)])
    assert ClaimStrategy(index).execute(Query(text="q"), Filters(), 10) == []
    assert index.calls == []


def test_mind_strategies_never_enter_the_search_config():
    from domain.retrieval.search_config import DEFAULT_STRATEGIES, KNOWN_STRATEGIES
    for name in ("concept", "claim"):
        assert name not in KNOWN_STRATEGIES
        assert name not in DEFAULT_STRATEGIES


def test_build_mind_strategies_builds_its_own_parts_without_connecting():
    from application.annotation.search_concepts import SearchConcepts
    from infrastructure.persistence.qdrant.repositories.claim_vector_repository import (
        ClaimVectorRepository,
    )
    from presentation.strategies import build_mind_strategies

    concept, claim = build_mind_strategies(object())
    assert (concept.name, claim.name) == ("concept", "claim")
    assert isinstance(concept.find_concepts, SearchConcepts)
    assert isinstance(claim.index, ClaimVectorRepository)
