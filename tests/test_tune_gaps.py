"""`TuneGaps`: stage `6/7 tune` — the search tune, the concept route, and the
gaps that a book and a tune have both failed become `stuck`.

Only a run that measured settles anything: a capture that failed, or a run
with nothing to measure, changes no gap (Q5). And a gap is made `stuck` only
after a recheck that decided (closed or open) under the active search
configuration: `rechecked_config` remembers the version.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime

import pytest

from application.growth.budget import LlmBudget
from application.growth.tune_gaps import TuneGaps
from application.growth.tune_measure import CaptureFailed
from application.growth.tune_search import TuneSearch
from domain.growth.budget import BudgetExhausted
from domain.growth.diary import stage_events
from domain.growth.gaps import GapSummary
from domain.growth.settings import GrowthSettings
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled

JUDGE = object()
T0 = datetime(2026, 11, 1)
# The active search configuration's version in these tests.
V = 11


def gap(gap_id: int, diagnosis: str = "missing", book_attempts: int = 0,
        tune_attempts: int = 0, state: str = "diagnosed",
        rechecked_config: int | None = None, tuned_after_book: bool = False) -> GapSummary:
    return GapSummary(gap_id, "demand", state, diagnosis, f"gap {gap_id}", 1, False, T0,
                      book_attempts, tune_attempts, rechecked_config, tuned_after_book)


class FakeActive:
    def __init__(self, version=V):
        self.version = version

    def current(self):
        return None, self.version


class FakeGaps:
    """`tune_targets` filters like `GapRepository.tune_targets`."""

    def __init__(self, gaps):
        self.rows = {g.id: g for g in gaps}
        self.states: list[tuple] = []
        self.tuned: list[list] = []

    def tune_targets(self):
        return [g for g in self.rows.values()
                if g.state in ("open", "diagnosed")
                and (g.diagnosis == "misranked"
                     or (g.diagnosis == "missing" and g.book_attempts >= 1))]

    def add_tune_attempt(self, gap_ids, version=V, day=None):
        self.tuned.append(list(gap_ids))
        for i in gap_ids:
            self.rows[i] = replace(self.rows[i], tune_attempts=self.rows[i].tune_attempts + 1,
                                   tuned_after_book=True)

    def set_state(self, gap_id, state):
        self.states.append((gap_id, state))
        self.rows[gap_id] = replace(self.rows[gap_id], state=state)

    def set_rechecked(self, gap_id, version):
        self.rows[gap_id] = replace(self.rows[gap_id], rechecked_config=version)


@dataclass
class FakeTune:
    """Counts a tune attempt for every target, as `TuneSearch` does, when it measured."""

    gaps: FakeGaps
    result: dict
    calls: list = field(default_factory=list)
    progress: object = None

    def __call__(self, judge, budget, min_net_wins, judge_calls, run_id="", origin="growth"):
        self.calls.append((judge, budget, min_net_wins, judge_calls, run_id, self.progress))
        if isinstance(self.result, Exception):
            raise self.result
        if self.result.get("measured"):
            self.gaps.add_tune_attempt([g.id for g in self.gaps.tune_targets()])
        return dict(self.result)


@dataclass
class FakeConceptRoute:
    calls: list = field(default_factory=list)
    progress: object = None

    def __call__(self, targets, max_questions):
        self.calls.append(([g.id for g in targets], max_questions, self.progress))
        return {"checked": 0, "reached": [], "failed": 0, "resolve_job_id": None}


class FakeCheckGap:
    def __init__(self, outcomes=None):
        self.outcomes = dict(outcomes or {})
        self.calls: list = []

    def __call__(self, gap_id, judge, budget, attempt_id):
        self.calls.append((gap_id, judge, attempt_id))
        outcome = self.outcomes.get(gap_id, "open")
        if isinstance(outcome, Exception):
            raise outcome
        if outcome == "deferred: budget":
            return {"outcome": "deferred", "served": 0, "total": 1, "judged": 0,
                    "budget_exhausted": True}
        return {"outcome": outcome, "served": 0, "total": 1, "judged": 1}


class Ledger:
    def __init__(self):
        self.n = 0

    def llm_used(self, cycle_id):
        return self.n

    def add_llm_call(self, cycle_id, role):
        self.n += 1


ACCEPTED = {"ran": True, "captured": True, "measured": True, "accepted": True}
REJECTED = {"ran": True, "captured": True, "measured": True, "accepted": False}


class World:
    def __init__(self, gaps, tune_result=None, outcomes=None):
        self.gaps = FakeGaps(gaps)
        self.tune = FakeTune(self.gaps, tune_result if tune_result is not None else REJECTED)
        self.concepts = FakeConceptRoute()
        self.check = FakeCheckGap(outcomes)
        self.active = FakeActive()
        self.budget = LlmBudget(Ledger(), "c9", 50)

    def __call__(self, gs: GrowthSettings | None = None, progress=None) -> dict:
        kwargs = {"progress": progress} if progress is not None else {}
        use_case = TuneGaps(self.gaps, self.tune, self.concepts, self.check, self.active,
                            **kwargs)
        return use_case(gs or GrowthSettings(max_book_attempts=3), JUDGE, self.budget, "c9")


def test_no_target_no_tune():
    w = World([gap(4, book_attempts=0), gap(5, state="closed", diagnosis="misranked")])
    assert w() == {"ran": False, "reason": "no gap to tune"}
    assert w.tune.calls == [] and w.concepts.calls == [] and w.check.calls == []


def test_the_tune_runs_with_the_settings_and_the_stage_progress():
    w = World([gap(4, book_attempts=1)])
    progress = NullProgress()
    w(GrowthSettings(tune_min_net_wins=5, tune_judge_calls=7), progress=progress)
    (judge, budget, min_net_wins, judge_calls, run_id, reporter), = w.tune.calls
    assert (judge, budget, min_net_wins, judge_calls, run_id) == (JUDGE, w.budget, 5, 7, "c9")
    assert reporter is progress and w.tune.progress is None


def test_a_rejected_tune_makes_the_gaps_that_had_both_stuck():
    # Gap 4 was already rechecked under the active version: no new recheck.
    w = World([gap(4, book_attempts=3, rechecked_config=V), gap(5, book_attempts=1)])
    out = w()
    assert w.gaps.tuned == [[4, 5]]
    assert w.gaps.states == [(4, "stuck")]
    assert out["stuck"] == [4] and out["closed"] == []
    assert w.check.calls == []
    assert "budget_exhausted" not in out


def test_a_rejected_tune_rechecks_a_gap_never_rechecked_under_the_active_config():
    w = World([gap(4, book_attempts=3, rechecked_config=V - 1)], outcomes={4: "open"})
    out = w()
    assert w.check.calls == [(4, JUDGE, None)]
    assert w.gaps.rows[4].rechecked_config == V
    assert w.gaps.states == [(4, "stuck")] and out["stuck"] == [4]


def test_a_rejected_tune_whose_recheck_closes_the_gap_makes_nothing_stuck():
    w = World([gap(4, book_attempts=3)], outcomes={4: "closed"})
    out = w()
    assert out["closed"] == [4] and out["stuck"] == [] and w.gaps.states == []


def test_an_accepted_tune_rechecks_the_eligible_gaps_first():
    w = World([gap(4, book_attempts=3), gap(5, book_attempts=1)], ACCEPTED,
              outcomes={4: "closed"})
    out = w()
    # The recheck records no book attempt; gap 5 still has books to try.
    assert w.check.calls == [(4, JUDGE, None)]
    assert out["closed"] == [4] and out["stuck"] == []
    assert w.gaps.states == []


def test_an_accepted_tune_that_did_not_close_the_gap_makes_it_stuck():
    w = World([gap(4, book_attempts=3)], ACCEPTED, outcomes={4: "open"})
    out = w()
    assert w.gaps.states == [(4, "stuck")] and out["stuck"] == [4]
    assert w.gaps.rows[4].rechecked_config == V


def test_a_gap_rechecked_under_an_older_config_is_rechecked_under_the_new_one():
    # Accepted: the active version is new, so an earlier decision does not count.
    w = World([gap(4, book_attempts=3, rechecked_config=V - 1)], ACCEPTED,
              outcomes={4: "closed"})
    out = w()
    assert w.check.calls == [(4, JUDGE, None)] and out["closed"] == [4]


@pytest.mark.parametrize("tune", [ACCEPTED, REJECTED])
def test_a_deferred_recheck_leaves_the_gap_for_the_next_tune(tune):
    w = World([gap(4, book_attempts=3)], tune, outcomes={4: "deferred"})
    out = w()
    assert w.check.calls == [(4, JUDGE, None)]
    assert w.gaps.states == [] and out["stuck"] == [] and out["closed"] == []
    assert w.gaps.rows[4].rechecked_config is None       # not a decision
    assert "budget_exhausted" not in out


def test_a_recheck_that_ran_out_of_budget_stops_the_loop():
    w = World([gap(4, book_attempts=3), gap(5, book_attempts=3)], ACCEPTED,
              outcomes={4: "deferred: budget", 5: "closed"})
    out = w()
    assert w.check.calls == [(4, JUDGE, None)]
    assert w.gaps.states == [] and out["budget_exhausted"] is True


def test_a_failing_recheck_is_counted_and_the_next_gap_is_settled():
    w = World([gap(4, book_attempts=3), gap(5, book_attempts=3)],
              outcomes={4: RuntimeError("store down"), 5: "open"})
    out = w()
    assert [c[0] for c in w.check.calls] == [4, 5]
    assert out["failed"] == 1 and out["stuck"] == [5]
    assert w.gaps.states == [(5, "stuck")]


@pytest.mark.parametrize("error", [AnnotatorUnavailable("quota"), JobCancelled("j")])
def test_quota_and_cancellation_in_a_recheck_rise(error):
    w = World([gap(4, book_attempts=3)], outcomes={4: error})
    with pytest.raises(type(error)):
        w()
    assert w.gaps.states == []


@pytest.mark.parametrize("error", [AnnotatorUnavailable("quota"), JobCancelled("j")])
def test_a_recheck_stopped_after_a_gap_was_made_stuck_carries_it_as_the_partial(error):
    """Gap 4 is stuck before quota (or a cancellation) on gap 5's recheck:
    the cycle's diary still gets the rejected tune and `gap_stuck`."""
    w = World([gap(4, book_attempts=3, rechecked_config=V), gap(5, book_attempts=3)],
              outcomes={5: error})
    with pytest.raises(type(error)) as raised:
        w()
    assert w.gaps.states == [(4, "stuck")]
    partial = raised.value.partial
    assert partial["stuck"] == [4] and partial["tune"] == REJECTED
    assert [e.kind for e in stage_events("tune", partial)] == ["tune_rejected", "gap_stuck"]


def test_a_gap_whose_third_book_failed_is_stuck_after_the_next_tune_and_recheck():
    # Tuned once before its third book: that tune does not count (finding 3).
    before = gap(4, book_attempts=3, tune_attempts=1, tuned_after_book=False)
    outage = World([before], {"ran": True, "captured": False, "measured": False,
                              "accepted": False})
    assert outage()["stuck"] == [] and outage.gaps.states == []

    w = World([before], REJECTED, outcomes={4: "open"})
    out = w()
    assert w.gaps.tuned == [[4]] and w.check.calls == [(4, JUDGE, None)]
    assert w.gaps.states == [(4, "stuck")] and out["stuck"] == [4]


def test_a_tune_that_predates_the_last_book_does_not_make_a_missing_gap_stuck():
    class TuneElsewhere(FakeTune):
        """Measured, but over a set that did not cover gap 4."""

        def __call__(self, *args, **kwargs):
            self.calls.append(args)
            return dict(self.result)

    w = World([gap(4, book_attempts=3, tune_attempts=2, tuned_after_book=False)])
    w.tune = TuneElsewhere(w.gaps, REJECTED)
    out = w()
    assert w.check.calls == [] and w.gaps.states == [] and out["stuck"] == []


def test_a_misranked_gap_is_stuck_after_three_tunes():
    w = World([gap(4, diagnosis="misranked", tune_attempts=2)])
    out = w()
    assert w.gaps.states == [(4, "stuck")] and out["stuck"] == [4]

    w = World([gap(4, diagnosis="misranked", tune_attempts=1)])
    out = w()
    assert w.gaps.states == [] and out["stuck"] == []


def test_an_outage_in_the_tune_makes_nothing_stuck():
    w = World([gap(4, book_attempts=3, tune_attempts=1)],
              {"ran": True, "captured": False, "measured": False, "accepted": False,
               "error": "qdrant down"})
    out = w()
    assert w.gaps.states == [] and w.check.calls == [] and w.gaps.tuned == []
    assert out["stuck"] == [] and out["tune"]["error"] == "qdrant down"


def test_a_run_with_nothing_to_measure_changes_no_gap():
    w = World([gap(4, book_attempts=3, tune_attempts=1)],
              {"ran": True, "captured": True, "questions": 0, "measured": False,
               "accepted": False})
    out = w()
    assert w.gaps.states == [] and w.check.calls == [] and out["stuck"] == []


def test_the_concept_route_runs_on_the_targets():
    w = World([gap(4, diagnosis="misranked"), gap(5, book_attempts=1), gap(6)])
    progress = NullProgress()
    out = w(GrowthSettings(diagnose_questions=4), progress=progress)
    assert w.concepts.calls == [([4, 5], 4, progress)]
    assert w.concepts.progress is None
    assert out["concepts"] == {"checked": 0, "reached": [], "failed": 0,
                               "resolve_job_id": None}


def test_an_exhausted_budget_in_the_tune_is_reported():
    w = World([gap(4, book_attempts=3)], {**ACCEPTED, "budget_exhausted": True})
    out = w()
    assert w.check.calls == []
    assert out["budget_exhausted"] is True
    # The accepted config waits for the next cycle's recheck: nothing stuck.
    assert w.gaps.states == [] and out["stuck"] == []


def test_a_recheck_skipped_by_the_budget_comes_first_in_the_next_cycle():
    """Cycle 1 accepts a config but has no budget left to recheck under it;
    cycle 2 rejects its candidate, and still rechecks before deciding."""
    w = World([gap(4, book_attempts=3)], {**ACCEPTED, "budget_exhausted": True},
              outcomes={4: "open"})
    w()
    assert w.check.calls == [] and w.gaps.states == []

    w.tune.result = REJECTED                      # cycle 2: the active version is still V
    out = w()
    assert w.check.calls == [(4, JUDGE, None)]
    assert w.gaps.states == [(4, "stuck")] and out["stuck"] == [4]


def test_a_rejected_tune_with_an_exhausted_budget_decides_only_what_was_rechecked():
    w = World([gap(4, book_attempts=3, rechecked_config=V), gap(5, book_attempts=3)],
              {**REJECTED, "budget_exhausted": True})
    out = w()
    # Gap 4 was decided under V and needs no call; gap 5 waits for its recheck.
    assert w.check.calls == []
    assert w.gaps.states == [(4, "stuck")] and out["budget_exhausted"] is True


def test_a_budget_spent_before_the_stage_rechecks_nothing_and_decides_what_it_can():
    # The cycle runs the stage with judging disabled after an earlier stage
    # spent the budget (M7): no recheck is started, none can be judged.
    w = World([gap(4, book_attempts=3, rechecked_config=V, tuned_after_book=True),
               gap(5, book_attempts=3)], REJECTED)
    w.budget = LlmBudget(Ledger(), "c9", 0)
    out = w()
    assert w.check.calls == []
    assert w.gaps.states == [(4, "stuck")] and out["budget_exhausted"] is True


def test_a_tune_that_fails_unexpectedly_does_not_fail_the_stage(caplog):
    w = World([gap(4, book_attempts=3, tune_attempts=1)], RuntimeError("store down"))
    with caplog.at_level("WARNING", logger="application.growth.tune_gaps"):
        out = w()
    [record] = caplog.records
    assert record.exc_info is not None                   # the traceback is logged
    assert out["tune"]["measured"] is False and "store down" in out["tune"]["error"]
    assert w.gaps.states == [] and w.check.calls == []
    assert len(w.concepts.calls) == 1


def test_a_budget_exhausted_raised_by_the_tune_ends_the_stage_reported():
    w = World([gap(4, book_attempts=3)], BudgetExhausted("spent"))
    out = w()
    assert out["budget_exhausted"] is True and w.gaps.states == []


@pytest.mark.parametrize("error", [AnnotatorUnavailable("quota"), JobCancelled("j")])
def test_quota_and_cancellation_in_the_tune_rise(error):
    w = World([gap(4, book_attempts=3)], error)
    with pytest.raises(type(error)):
        w()
    assert w.gaps.states == []


# The real TuneSearch underneath (Q3, Q5): only what it counts settles.

def _real_tune(gaps: FakeGaps, measure):
    from test_tune_search import P, FakeConfigs, FakeJudgeSearch
    from test_tune_search import FakeActive as TuneActive
    return TuneSearch(measure, FakeConfigs(), TuneActive(P, 2), FakeJudgeSearch(), gaps)


def test_a_covered_missing_gap_without_a_book_attempt_keeps_its_tune_attempts_at_zero():
    from test_tune_search import BEST, P, FakeMeasure, gap_q, relevant, replayed, wins

    qs = [gap_q("a", gap_id=4), gap_q("b", gap_id=7), gap_q("c", gap_id=7)]
    active = replayed(qs)
    measure = FakeMeasure(qs, relevant("abc"), [4, 7],
                          {P.key(): active, BEST.key(): replayed(qs, wins("abc"))},
                          default=active)
    gaps = FakeGaps([gap(4, book_attempts=3), gap(7, book_attempts=0)])
    budget = LlmBudget(Ledger(), "c9", 50)
    tune = _real_tune(gaps, measure)
    out = TuneGaps(gaps, tune, FakeConceptRoute(), FakeCheckGap({4: "open"}), tune.active)(
        GrowthSettings(max_book_attempts=3), JUDGE, budget, "c9")

    assert out["tune"]["measured"] is True and out["tune"]["tuned_gaps"] == [4]
    assert gaps.rows[7].tune_attempts == 0 and gaps.rows[4].tune_attempts == 1
    assert gaps.states == [(4, "stuck")]


def test_a_real_capture_failure_changes_no_gap():
    from test_tune_search import FakeMeasure, gap_q

    qs = [gap_q("a", gap_id=4)]
    measure = FakeMeasure(qs, capture_error=CaptureFailed("qdrant down"))
    gaps = FakeGaps([gap(4, book_attempts=3, tune_attempts=1)])
    check = FakeCheckGap()
    tune = _real_tune(gaps, measure)
    out = TuneGaps(gaps, tune, FakeConceptRoute(), check, tune.active)(
        GrowthSettings(max_book_attempts=3), JUDGE, LlmBudget(Ledger(), "c9", 50), "c9")

    assert out["tune"]["measured"] is False and out["tune"]["captured"] is False
    assert gaps.tuned == [] and gaps.states == [] and check.calls == []
