"""ResolveConcepts with fake store, neighbours and judge: which pairs merge,
which go to the judge, and what is written."""
from __future__ import annotations

import pytest

from application.annotation.resolve_concepts import ResolveConcepts
from domain.annotation.resolution import ConceptLabel, ConceptVerdict, reoriented
from shared.exceptions import AnnotatorUnavailable


def _label(id: int, books: int = 1, fragments: int = 1) -> ConceptLabel:
    return ConceptLabel(id=id, key=f"k{id}", label_en=f"L{id}", label_pt="",
                        books=books, fragments=fragments, quotes=())


class Store:
    def __init__(self, labels, judged=None):
        self._labels = labels
        self._judged = dict(judged or {})
        self.merges, self.links, self.verdicts = [], [], []

    def labels(self):
        return list(self._labels)

    def merge(self, from_id, into_id, method, score, prompt_version=""):
        self.merges.append((from_id, into_id, method))

    def link(self, a_id, b_id, kind):
        self.links.append((a_id, b_id, kind))

    def judged(self, prompt_version):
        return dict(self._judged)

    def record_verdict(self, a_key, b_key, verdict, prompt_version):
        self.verdicts.append((tuple(sorted((a_key, b_key))), verdict, prompt_version))
        # Like the repository: keys sorted, the verdict turned with them.
        self._judged[tuple(sorted((a_key, b_key)))] = reoriented(verdict, a_key > b_key)


class Neighbours:
    def __init__(self, pairs, similarities=None):
        self.pairs = pairs  # {(a, b): score}
        self.similarities = similarities or {}  # {(a, b): cosine}
        self.synced = None
        self.asked: list = []

    def similarity(self, pairs):
        self.asked.append(list(pairs))
        return {pair: self.similarities.get(pair, 0.0) for pair in pairs}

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


def test_dry_run_merges_and_links_nothing_but_keeps_the_verdicts() -> None:
    store = Store([_label(1), _label(2), _label(3), _label(4)])
    judge = Judge({(3, 4): "same"})
    seen = []
    result = _resolve(store, Neighbours({(1, 2): 0.95, (3, 4): 0.85}), judge)(
        dry_run=True, on_merge=lambda kept, gone, score, method: seen.append(
            (kept.id, gone.id, method)))
    assert store.merges == [] and store.links == []
    assert store.verdicts == [(("k3", "k4"), "same", "c1")]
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


def test_dry_run_verdicts_are_reused_by_the_real_run() -> None:
    # The preview pays for the judge once; the real run applies its verdicts.
    labels = [_label(i) for i in (1, 2, 3, 4)]
    store = Store(labels)
    judge = Judge({(1, 2): "same", (3, 4): "narrower"})
    neighbours = Neighbours({(1, 2): 0.85, (3, 4): 0.84})
    preview = _resolve(store, neighbours, judge)(dry_run=True)
    assert store.merges == [] and store.links == []
    assert preview["merged_judge"] == 1 and preview["linked"] == 1

    real_judge = Judge()
    real = _resolve(store, neighbours, real_judge)()
    assert real_judge.calls == []
    assert store.merges == [(2, 1, "judge")]
    assert store.links == [(4, 3, "broader")]
    assert real["merged_judge"] == 1 and real["judged_pairs"] == 0


def test_a_recorded_verdict_keeps_its_direction() -> None:
    # Keys sort the other way round from ids: "k10" < "k9".
    labels = [_label(9), _label(10)]
    store = Store(labels)
    _resolve(store, Neighbours({(9, 10): 0.85}), Judge({(9, 10): "broader"}))(dry_run=True)
    assert store._judged == {("k10", "k9"): "narrower"}
    _resolve(store, Neighbours({(9, 10): 0.85}), Judge())()
    assert store.links == [(9, 10, "broader")]


def test_reoriented_flips_only_the_directed_verdicts() -> None:
    assert [reoriented(v, True) for v in ("same", "broader", "narrower", "related",
                                          "distinct")] == [
        "same", "narrower", "broader", "related", "distinct"]
    assert reoriented("broader", False) == "broader"


def test_judge_batches_are_reported_as_detail() -> None:
    # The job page shows the judge stage moving, batch by batch.
    class Spy:
        def __init__(self):
            self.details = []

        def __getattr__(self, name):
            return lambda *a, **k: None

        def detail(self, text):
            self.details.append(text)

    spy = Spy()
    labels = [_label(i) for i in (1, 2, 3, 4)]
    _resolve(Store(labels), Neighbours({(1, 2): 0.85, (3, 4): 0.86}), Judge(),
             batch_max=1, progress=spy)()
    assert [d for d in spy.details if d.startswith("judge")] == [
        "judge batch 1/2 (2 pairs)", "judge batch 2/2 (2 pairs)"]


def _pt(id: int, pt: str, books: int = 1) -> ConceptLabel:
    return ConceptLabel(id=id, key=f"k{id}", label_en=f"L{id}", label_pt=pt,
                        books=books, fragments=1, quotes=())


def test_same_label_pt_pairs_go_to_the_judge_below_the_band() -> None:
    will, volition = _pt(1, "Vontade", books=3), _pt(2, "vontade")
    store = Store([will, volition])
    judge = Judge()
    neighbours = Neighbours({}, similarities={(1, 2): 0.70})
    result = ResolveConcepts(store=store, neighbours=neighbours, judge=judge, k=8,
                             judge_min=0.84, merge_score=0.94)()
    assert judge.calls == [[(1, 2)]]
    assert neighbours.asked == [[(1, 2)]]
    assert store.merges == []
    assert result["label_pt_pairs"] == 1


def test_same_label_pt_pair_above_merge_score_merges_by_vector() -> None:
    store = Store([_pt(1, "Vontade", books=3), _pt(2, "vontade")])
    judge = Judge()
    result = ResolveConcepts(store=store, neighbours=Neighbours({}, {(1, 2): 0.96}),
                             judge=judge, k=8, judge_min=0.84, merge_score=0.94)()
    assert store.merges == [(2, 1, "vector")]
    assert judge.calls == []
    assert result["merged_vector"] == 1


def test_no_judge_counts_pending_pairs_and_records_nothing() -> None:
    labels = [_pt(1, "Vontade"), _pt(2, "vontade"), _pt(3, ""), _pt(4, ""),
              _pt(5, "x"), _pt(6, "y")]
    store = Store(labels)

    class NeverJudge(Judge):
        def judge(self, pairs):
            raise AssertionError("the judge was called")

    def no_record(*args):
        raise AssertionError("a verdict was recorded")

    store.record_verdict = no_record
    neighbours = Neighbours({(3, 4): 0.86, (5, 6): 0.97}, similarities={(1, 2): 0.7})
    result = ResolveConcepts(store=store, neighbours=neighbours, judge=NeverJudge(),
                             k=8, judge_min=0.84, merge_score=0.94)(
        dry_run=True, ask_judge=False)
    # (3, 4) is in the band, (1, 2) shares its label_pt; (5, 6) merges by vector
    assert result["pending_judge"] == 2
    assert result["label_pt_pairs"] == 1
    assert result["merged_vector"] == 1
    assert result["judged_pairs"] == 0


def test_a_link_to_a_concept_merged_earlier_in_the_same_batch_is_skipped() -> None:
    # One judge batch answers (1, 2) "same" and (1, 3) "related". The merge
    # takes 1 away (2 is in more books) before the second verdict is applied,
    # so linking 1 would point at a deleted concept. The judge said nothing
    # about 2 and 3: no link, but the verdict is kept so it is not asked again.
    store = Store([_label(1, books=1), _label(2, books=3), _label(3, books=2)])
    judge = Judge({(1, 2): "same", (1, 3): "related"})
    result = _resolve(store, Neighbours({(1, 2): 0.86, (1, 3): 0.85}), judge)()
    assert judge.calls == [[(1, 2), (1, 3)]]
    assert store.merges == [(1, 2, "judge")]
    assert store.links == []
    assert result["linked"] == 0
    assert (("k1", "k3"), "related", "c1") in store.verdicts
