"""The tuning grid, hits, net wins and acceptance, as pure functions."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import pytest

from domain.evaluation.tuning import (MeasureQuestion, Scored, acceptance, compare, family, grid,
                                      gold_rejection, is_hit, rank_scored, distance)
from domain.growth.gaps import GapSummary, stuck_after_tune, waiting_for_tune
from domain.growth.records import SEARCH_ORIGINS, TRAFFIC_ORIGINS
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind
from domain.retrieval.search_config import MAX_WEIGHT, SearchParams

ACTIVE = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "sparse": 1.0, "lexical": 1.2},
                         60, 0.05, 12)


def test_the_grid_around_dense_lexical_has_28_candidates_and_never_the_active():
    g = grid(ACTIVE)
    assert len(g) == 28 and ACTIVE.key() not in {p.key() for p in g}
    assert {p.rrf_k for p in g if len(p.strategies) == 2} == {30, 60, 90}
    assert {p.weight_map()["lexical"] for p in g if len(p.strategies) == 2} == {1.0, 1.2, 1.4}


def test_weights_never_go_below_zero():
    low = SearchParams.of(("dense", "lexical"), {"dense": 0.1, "lexical": 1.0}, 60, 0.05, 12)
    assert min(p.weight_map()["dense"] for p in grid(low)) == 0.0


def test_the_family_is_every_subset_with_the_same_weights():
    fam = family(ACTIVE)
    assert [p.strategies for p in fam] == [("dense",), ("lexical",), ("dense", "lexical")]
    assert all(p.weight_map() == ACTIVE.weight_map() and p.rrf_k == ACTIVE.rrf_k for p in fam)


def test_a_gold_hit_is_its_rank_and_any_other_hit_is_a_relevant_passage():
    gold_q = MeasureQuestion("g1", "q", "gold", expect={"contains": "x"}, anchor_books=(1,))
    gap_q = MeasureQuestion("q:n", "q", "gap", norm="n", gap_id=4, gap_state="open")
    assert is_hit(gold_q, 3, [], {}) and not is_hit(gold_q, None, [(1, "a")], {(1, "a"): "relevant"})
    assert is_hit(gap_q, None, [(1, "a")], {(1, "a"): "client"})
    assert not is_hit(gap_q, None, [(1, "a")], {(1, "a"): "partial"})
    assert not is_hit(gap_q, None, [(1, str(i)) for i in range(9)], {(1, "8"): "relevant"})


def test_net_wins_are_pairwise():
    assert compare({"a": True, "b": False, "c": True}, {"a": False, "b": True, "c": True}) == (0, ["b"], ["a"])


@pytest.mark.parametrize("net,deg_a,deg_c,lost,accepted", [
    (3, 1, 1, [], True), (2, 1, 1, [], False), (5, 0, 1, [], False), (5, 2, 1, ["q:x"], False)])
def test_acceptance_needs_all_three(net, deg_a, deg_c, lost, accepted):
    assert acceptance(net, 3, deg_a, deg_c, lost)[0] is accepted


def test_acceptance_without_gold_counts_the_degradation_as_not_worse():
    # An empty gold set has no degradation to compare: None on both sides, no division.
    assert acceptance(3, 3, None, None, []) == (True, [])
    assert acceptance(1, 3, None, None, []) == (False, ["net wins 1 < 3"])


def test_acceptance_names_its_reasons():
    ok, reasons = acceptance(1, 3, 0, 2, ["q:x", "q:y"])
    assert not ok
    assert reasons == ["net wins 1 < 3", "degradation 2 > 0",
                       "closed gap questions lost: q:x, q:y"]


def test_the_best_candidate_wins_on_net_then_mrr_then_distance():
    near = replace(ACTIVE, rrf_k=30)
    far = SearchParams.of(("dense", "lexical"), {"dense": 1.2, "lexical": 1.4}, 90, 0.05, 12)
    ranked = rank_scored([Scored(far, 4, 0.5), Scored(near, 4, 0.5), Scored(ACTIVE, 2, 0.9)], ACTIVE)
    assert [s.params for s in ranked] == [near, far, ACTIVE]


def test_phase_three_vocabulary_and_settings():
    assert "tune" in SEARCH_ORIGINS and "tune" not in TRAFFIC_ORIGINS
    assert JobKind.TUNE_SEARCH == "tune_search"
    gs = GrowthSettings()
    assert (gs.tune_min_net_wins, gs.tune_judge_calls) == (3, 15)
    assert len(GrowthSettings(tune_min_net_wins=0, tune_judge_calls=101).validate(("codex",))) == 2


def test_the_jobs_reference_lists_every_job_kind():
    from pathlib import Path

    doc = (Path(__file__).resolve().parents[1] / "docs" / "COMANDOS.md").read_text(
        encoding="utf-8")
    row = next(line for line in doc.splitlines() if line.startswith("| `kind` |"))
    listed = {part.strip(" `") for part in row.split("|")[2].split(",")}
    assert listed == {k.value for k in JobKind}


def test_stuck_after_tune_needs_a_tune_and_the_book_limit():
    g = lambda **kw: GapSummary(4, "demand", "diagnosed", kw.pop("diagnosis", "missing"), "", 1, False,
                                datetime(2026, 11, 1), kw.pop("books", 3), **kw)
    assert not stuck_after_tune(g(tune_attempts=0), 3)
    assert stuck_after_tune(g(tune_attempts=1, tuned_after_book=True), 3)
    assert not stuck_after_tune(g(books=2, tune_attempts=1, tuned_after_book=True), 3)
    assert stuck_after_tune(g(diagnosis="misranked", books=0, tune_attempts=3), 3)
    assert not stuck_after_tune(g(diagnosis="misranked", books=0, tune_attempts=2), 3)


def test_a_tune_that_predates_the_last_book_does_not_make_a_missing_gap_stuck():
    g = GapSummary(4, "demand", "diagnosed", "missing", "", 1, False, datetime(2026, 11, 1), 3,
                   tune_attempts=2, tuned_after_book=False)
    assert waiting_for_tune(g, 3) and not stuck_after_tune(g, 3)


def test_acceptance_with_one_sided_none_is_a_caller_bug():
    with pytest.raises(ValueError):
        acceptance(5, 3, None, 1, [])
    with pytest.raises(ValueError):
        acceptance(5, 3, 1, None, [])


def test_a_full_tie_goes_to_the_earlier_grid_entry():
    a = SearchParams.of(("dense", "lexical"), {"dense": 1.2, "lexical": 1.2}, 60, 0.05, 12)
    b = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.4}, 60, 0.05, 12)
    assert distance(ACTIVE, a) == distance(ACTIVE, b) == 1
    assert [s.params for s in rank_scored([Scored(b, 2, 0.5), Scored(a, 2, 0.5)], ACTIVE)] == [b, a]
    assert [s.params for s in rank_scored([Scored(a, 2, 0.5), Scored(b, 2, 0.5)], ACTIVE)] == [a, b]


def test_distance_counts_swapped_strategies_changed_weights_and_k():
    assert distance(ACTIVE, ACTIVE) == 0
    assert distance(ACTIVE, replace(ACTIVE, rrf_k=30)) == 1
    assert distance(ACTIVE, SearchParams.of(("dense", "lexical"), {"dense": 1.2, "lexical": 1.2}, 60, 0.05, 12)) == 1
    assert distance(ACTIVE, replace(ACTIVE, strategies=("dense",))) == 1
    assert distance(ACTIVE, replace(ACTIVE, strategies=("dense", "sparse"))) == 2
    assert distance(ACTIVE, replace(ACTIVE, rerank_candidates=40)) == 0


def test_waiting_for_tune_is_a_missing_gap_at_the_book_limit():
    g = lambda **kw: GapSummary(4, "demand", "diagnosed", kw.pop("diagnosis", "missing"), "", 1, False,
                                datetime(2026, 11, 1), kw.pop("books", 3))
    assert waiting_for_tune(g(), 3) and waiting_for_tune(g(books=5), 3)
    assert not waiting_for_tune(g(books=2), 3)
    assert not waiting_for_tune(g(diagnosis="misranked"), 3)


# The pairwise gold guard (final review, finding 1): the family degradation
# tables of two different families never compare a candidate with the active.

def test_a_candidate_that_loses_more_gold_top1_than_it_gains_is_rejected():
    active = {"g1": 1, "g2": 1, "g3": 2}
    ok, reasons = acceptance(5, 3, 0, 0, [], active, {"g1": 2, "g2": 2, "g3": 1})
    assert not ok and "gold top-1 lost: 2 lost, 1 gained" in reasons
    # Lost g1, gained g3: even, and the MRR is unchanged.
    assert acceptance(5, 3, 0, 0, [], active, {"g1": 2, "g2": 1, "g3": 1}) == (True, [])


def test_a_candidate_whose_gold_mrr_drops_beyond_the_tolerance_is_rejected():
    active = {"g1": 1, "g2": 2}                                      # mrr 0.75
    assert acceptance(5, 3, 0, 0, [], active, {"g1": 1, "g2": 3}) == (
        False, ["gold mrr dropped: 0.667 < 0.750"])
    # Within 0.01 of the active's: not a drop.
    many = {f"g{i}": 2 for i in range(60)}
    assert acceptance(5, 3, 0, 0, [], many, {**many, "g0": 3}) == (True, [])


def test_an_empty_gold_set_passes_the_gold_guard():
    assert acceptance(3, 3, None, None, [], {}, {}) == (True, [])
    assert gold_rejection(None, None, {}, {}) == []


def test_the_gold_reasons_come_between_the_degradation_and_the_closed_gaps():
    ok, reasons = acceptance(1, 3, 0, 2, ["q:x"], {"g1": 1}, {"g1": None})
    assert not ok
    assert reasons == ["net wins 1 < 3", "degradation 2 > 0",
                       "gold top-1 lost: 1 lost, 0 gained",
                       "gold mrr dropped: 0.000 < 1.000",
                       "closed gap questions lost: q:x"]
    assert gold_rejection(0, 2, {"g1": 1}, {"g1": None}) == reasons[1:4]


def test_grid_weights_never_go_above_the_validate_maximum():
    high = SearchParams.of(("dense", "lexical"), {"dense": 9.9, "lexical": 1.0}, 60, 0.05, 12)
    assert max(p.weight_map()["dense"] for p in grid(high)) == MAX_WEIGHT == 10.0
    assert all(not p.validate() for p in grid(high))
