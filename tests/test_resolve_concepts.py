"""ResolveConcepts with fake store, neighbours and judge: which pairs merge,
which go to the judge, and what is written."""
from __future__ import annotations

import pytest

from application.annotation.resolve_concepts import ResolveConcepts
from domain.annotation.resolution import ConceptLabel, ConceptVerdict
from shared.exceptions import AnnotatorUnavailable


def _label(id: int, books: int = 1, fragments: int = 1) -> ConceptLabel:
    return ConceptLabel(id=id, key=f"k{id}", label_en=f"L{id}", label_pt="",
                        books=books, fragments=fragments, quotes=())


class Store:
    def __init__(self, labels, judged=()):
        self._labels = labels
        self._judged = set(judged)
        self.merges, self.links, self.verdicts = [], [], []

    def labels(self):
        return list(self._labels)

    def merge(self, from_id, into_id, method, score, prompt_version=""):
        self.merges.append((from_id, into_id, method))

    def link(self, a_id, b_id, kind):
        self.links.append((a_id, b_id, kind))

    def judged(self, prompt_version):
        return set(self._judged)

    def record_verdict(self, a_key, b_key, verdict, prompt_version):
        self.verdicts.append((tuple(sorted((a_key, b_key))), verdict, prompt_version))
        self._judged.add(tuple(sorted((a_key, b_key))))


class Neighbours:
    def __init__(self, pairs):
        self.pairs = pairs  # {(a, b): score}
        self.synced = None

    def sync(self, labels):
        self.synced = [l.id for l in labels]
        return len(labels)

    def neighbours(self, concept_id, k, min_score):
        out = []
        for (a, b), score in self.pairs.items():
            if score < min_score:
                continue
            if a == concept_id:
                out.append((b, score))
            elif b == concept_id:
                out.append((a, score))
        return sorted(out, key=lambda p: -p[1])[:k]


class Judge:
    provider, model, prompt_version = "p", "m", "c1"

    def __init__(self, verdicts=None, fail=0):
        self.verdicts = verdicts or {}  # {(a, b): verdict}
        self.fail = fail
        self.calls = []

    def judge(self, pairs):
        self.calls.append([(p.a.id, p.b.id) for p in pairs])
        if self.fail:
            self.fail -= 1
            raise ValueError("broken reply")
        return [ConceptVerdict(p.a.id, p.b.id,
                               self.verdicts.get((p.a.id, p.b.id), "distinct"))
                for p in pairs]


def _resolve(store, neighbours, judge, **kw) -> ResolveConcepts:
    return ResolveConcepts(store=store, neighbours=neighbours, judge=judge,
                           k=8, judge_min=0.80, merge_score=0.92, **kw)


def test_high_score_merges_without_the_judge() -> None:
    store = Store([_label(1, books=1), _label(2, books=3)])
    judge = Judge()
    result = _resolve(store, Neighbours({(1, 2): 0.95}), judge)()
    assert store.merges == [(1, 2, "vector")]
    assert judge.calls == []
    assert result["merged_vector"] == 1 and result["concepts_after"] == 1


def test_band_goes_to_the_judge_once() -> None:
    store = Store([_label(1), _label(2)])
    judge = Judge({(1, 2): "same"})
    first = _resolve(store, Neighbours({(1, 2): 0.85}), judge)()
    assert judge.calls == [[(1, 2)]]
    assert store.merges == [(2, 1, "judge")]
    assert store.verdicts == [(("k1", "k2"), "same", "c1")]
    assert first["merged_judge"] == 1 and first["judged_pairs"] == 1

    second_judge = Judge()
    store_again = Store([_label(1), _label(2)], judged=store._judged)
    _resolve(store_again, Neighbours({(1, 2): 0.85}), second_judge)()
    assert second_judge.calls == []


def test_broader_and_related_become_links() -> None:
    store = Store([_label(i) for i in (1, 2, 3, 4, 5)])
    judge = Judge({(1, 2): "broader", (3, 4): "narrower", (1, 5): "related"})
    result = _resolve(store, Neighbours({(1, 2): 0.85, (3, 4): 0.84,
                                         (1, 5): 0.83}), judge)()
    assert sorted(store.links) == [(1, 2, "broader"), (1, 5, "related"),
                                   (4, 3, "broader")]
    assert result["linked"] == 3 and store.merges == []


def test_pair_of_an_already_merged_concept_is_skipped() -> None:
    # A (1) is in one book, B (2) in three: A goes away in the vector merge,
    # and its pair with C (3) must not reach the judge.
    store = Store([_label(1, books=1), _label(2, books=3), _label(3, books=2)])
    judge = Judge()
    _resolve(store, Neighbours({(1, 2): 0.95, (1, 3): 0.85}), judge)()
    assert store.merges == [(1, 2, "vector")]
    assert judge.calls == []


def test_dry_run_writes_nothing() -> None:
    store = Store([_label(1), _label(2), _label(3), _label(4)])
    judge = Judge({(3, 4): "same"})
    seen = []
    result = _resolve(store, Neighbours({(1, 2): 0.95, (3, 4): 0.85}), judge)(
        dry_run=True, on_merge=lambda kept, gone, score, method: seen.append(
            (kept.id, gone.id, method)))
    assert store.merges == [] and store.links == [] and store.verdicts == []
    assert result["merged_vector"] == 1 and result["merged_judge"] == 1
    assert result["concepts_after"] == 2 and result["multi_book_after"] is None
    assert seen == [(1, 2, "vector"), (3, 4, "judge")]


def test_three_failed_judge_batches_stop_the_job() -> None:
    labels = [_label(i) for i in range(1, 9)]
    pairs = {(1, 2): 0.95, (3, 4): 0.85, (5, 6): 0.84, (7, 8): 0.83}
    store = Store(labels)
    judge = Judge(fail=3)
    with pytest.raises(AnnotatorUnavailable):
        _resolve(store, Neighbours(pairs), judge, batch_max=1)()
    assert store.merges == [(2, 1, "vector")]
    assert len(judge.calls) == 3


def test_a_verdict_for_a_pair_not_asked_is_ignored() -> None:
    class Stray(Judge):
        def judge(self, pairs):
            return [ConceptVerdict(1, 9, "same")]
    store = Store([_label(1), _label(2)])
    result = _resolve(store, Neighbours({(1, 2): 0.85}), Stray())()
    assert store.merges == [] and result["judged_pairs"] == 0
