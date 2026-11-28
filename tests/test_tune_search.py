"""`TuneSearch`: the grid's best candidate, judged, accepted beyond noise, recorded.

Every candidate is replayed over one capture and scored by net wins against
the active configuration; only the best gets its unjudged passages judged,
and only while the judge could still change the verdict (E-f). Accepted or
not, the best is recorded in `search_config`; accepted, it becomes the active
one. A capture or replay that fails records nothing and counts no tune
attempt (T7), and the attempt goes only to the covered gaps that are tune
targets at the time of the run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

import pytest

from application.growth import tune_search as tune_module
from application.growth.budget import LlmBudget
from application.growth.search_and_judge import JudgedSearch
from application.growth.tune_measure import CaptureFailed, Replayed
from application.growth.tune_search import TuneSearch, TuneSearchJob
from domain.chunking.fragment import Fragment
from domain.evaluation.tuning import MeasureQuestion, grid
from domain.growth.gaps import GapSummary
from domain.growth.records import Judgement, passage_key
from domain.growth.settings import GrowthSettings
from domain.retrieval.passage import Passage
from domain.retrieval.search_config import (ACTIVE_CHANGED, SearchConfig, SearchParams,
                                            superseded)
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled

TODAY = date(2026, 11, 28)
P = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.0}, 60, 0.05, 12)
BEST = SearchParams.of(("dense", "lexical"), {"dense": 1.2, "lexical": 1.0}, 60, 0.05, 12)
DENSE = SearchParams.of(("dense",), {"dense": 1.0, "lexical": 1.0}, 60, 0.05, 12)
LEXICAL = SearchParams.of(("lexical",), {"dense": 1.0, "lexical": 1.0}, 60, 0.05, 12)
JUDGE = object()


def passage(book_id: int, path: str) -> Passage:
    return Passage(fragment=Fragment(book_id=book_id, path=path, work_key="w",
                                     global_order=0, text="t"), score=0.5)


def gap_q(name: str, state: str = "open", gap_id: int = 4) -> MeasureQuestion:
    return MeasureQuestion(f"q:{name}", f"question {name}", "gap", norm=name,
                           gap_id=gap_id, gap_state=state)


def served_q(name: str) -> MeasureQuestion:
    return MeasureQuestion(f"q:{name}", f"question {name}", "served", norm=name)


def gold_q(qid: str) -> MeasureQuestion:
    return MeasureQuestion(qid, f"question {qid}", "gold", expect={"contains": "x"},
                           anchor_books=(11,))


def replayed(questions, tops: dict | None = None, ranks: dict | None = None) -> Replayed:
    tops = tops or {}
    return Replayed(ranks=dict(ranks or {}),
                    top={q.id: [passage(b, p) for b, p in tops.get(q.id, [])]
                         for q in questions})


def wins(names: str) -> dict:
    """The best's top-8 holding each question's relevant passage."""
    return {f"q:{n}": [(1, n)] for n in names}


def relevant(names: str) -> dict:
    return {n: {(1, n): "relevant"} for n in names}


@dataclass
class FakeMeasure:
    questions_: list
    verdicts: dict = field(default_factory=dict)
    covered: list = field(default_factory=list)
    # params.key() -> Replayed; anything unscripted replays as `default`.
    replays: dict = field(default_factory=dict)
    default: Replayed | None = None
    capture_error: Exception | None = None
    fail_keys: tuple = ()
    progress: object = field(default_factory=NullProgress)
    calls: list = field(default_factory=list)
    progress_seen: list = field(default_factory=list)

    def questions(self):
        self.calls.append("questions")
        return (list(self.questions_), {n: dict(v) for n, v in self.verdicts.items()},
                list(self.covered))

    def capture(self, questions, names):
        self.calls.append(("capture", tuple(names)))
        self.progress_seen.append(self.progress)
        if self.capture_error is not None:
            raise self.capture_error
        return {"names": tuple(names)}

    def replay(self, params, questions, captured):
        self.calls.append(("replay", params.key()))
        if params.key() in self.fail_keys:
            raise CaptureFailed("qdrant down")
        return self.replays.get(params.key(), self.default)


class FakeConfigs:
    """`now_active`: the version another process activated meanwhile (None: no race)."""

    def __init__(self):
        self.added: list = []
        self.expected: list = []
        self.now_active: int | None = None

    def add(self, params, origin, active, measures, expected_active=None):
        self.expected.append(expected_active)
        if active and self.now_active is not None and self.now_active != expected_active:
            active, measures = False, superseded(measures)
        self.added.append((params, origin, active, measures))
        return SearchConfig(version=10 + len(self.added), params=params, origin=origin,
                            active=active, measures=measures)


class FakeActive:
    def __init__(self, params: SearchParams, version: int | None):
        self.params = params
        self.version = version
        self.invalidated = 0

    def current(self):
        return self.params, self.version

    def invalidate(self):
        self.invalidated += 1


def _gap(gap_id: int) -> GapSummary:
    return GapSummary(id=gap_id, origin="demand", state="open", diagnosis="misranked",
                      label="l", distinct_questions=1, has_feedback=False,
                      created_at=datetime(2026, 11, 28), book_attempts=0)


class FakeGaps:
    def __init__(self, targets=()):
        self.targets = list(targets)
        self.tuned: list = []
        self.tuned_under: list = []

    def tune_targets(self):
        return [_gap(i) for i in self.targets]

    def add_tune_attempt(self, gap_ids, version, day):
        self.tuned.append(list(gap_ids))
        self.tuned_under.append((version, day))


class FakeJudgeSearch:
    """Judges every passage `irrelevant` unless scripted; `errors` are raised
    in order, one per call (`None`: that call succeeds)."""

    def __init__(self, verdicts: dict | None = None, errors=()):
        self.verdicts = verdicts or {}
        self.errors = list(errors)
        self.calls: list = []
        self.judged: list = []

    def judge_passages(self, question, params, origin, passages, judge, budget):
        assert judge is JUDGE
        self.calls.append((question, params, origin,
                           [(p.fragment.book_id, p.fragment.path) for p in passages]))
        error = self.errors.pop(0) if self.errors else None
        if error is not None:
            raise error
        budget.spend("judge")
        per = {passage_key(p.fragment.book_id, p.fragment.path):
               self.verdicts.get((p.fragment.book_id, p.fragment.path), "irrelevant")
               for p in passages}
        self.judged.append(question)
        judgement = Judgement(len(self.calls), "partial", per, "j1", "fake", "m")
        return JudgedSearch(passages, False, len(self.calls), None, judgement)


class Ledger:
    def __init__(self):
        self.n = 0

    def llm_used(self, cycle_id):
        return self.n

    def add_llm_call(self, cycle_id, role):
        self.n += 1


def budget(limit: int = 50) -> LlmBudget:
    return LlmBudget(Ledger(), "r1", limit)


class World:
    def __init__(self, measure: FakeMeasure, targets=(), active: FakeActive | None = None,
                 judge_search: FakeJudgeSearch | None = None, progress=None):
        self.measure = measure
        self.configs = FakeConfigs()
        self.active = active or FakeActive(P, 2)
        self.gaps = FakeGaps(targets)
        self.judge_search = judge_search or FakeJudgeSearch()
        kwargs = {"progress": progress} if progress is not None else {}
        self.tune = TuneSearch(measure, self.configs, self.active, self.judge_search,
                               self.gaps, today=lambda: TODAY, **kwargs)

    def __call__(self, min_net_wins: int = 3, judge_calls: int = 15, limit: int = 50,
                 run_id: str = "r1") -> dict:
        return self.tune(JUDGE, budget(limit), min_net_wins, judge_calls, run_id=run_id)


def world(questions, verdicts=None, best_tops=None, active_tops=None, covered=(4,),
          targets=(4,), **kwargs) -> World:
    """The active (and every unscripted candidate) answers `active_tops`; BEST
    answers `best_tops`."""
    active = replayed(questions, active_tops)
    measure = FakeMeasure(questions, verdicts or {}, list(covered),
                          {P.key(): active, BEST.key(): replayed(questions, best_tops)},
                          default=active)
    return World(measure, targets, **kwargs)


def test_a_candidate_with_enough_net_wins_becomes_the_active_config():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"))
    out = w()

    [(params, origin, active, measures)] = w.configs.added
    assert (params, origin, active) == (BEST, "growth", True)
    assert measures["net_wins"] == 3
    assert measures["candidate_only"] == ["q:a", "q:b", "q:c"] and measures["active_only"] == []
    assert (measures["run"], measures["compared_to"]) == ("r1", 2)
    assert measures["questions"] == {"gold": 0, "gap": 3, "served": 0}
    assert measures["candidates"] == len(grid(P))
    assert (measures["accepted"], measures["reasons"]) == (True, [])
    assert (measures["judged"], measures["budget_exhausted"], measures["closed_lost"]) == (
        0, False, [])
    assert w.active.invalidated == 1
    assert ("capture", ("dense", "lexical")) in w.measure.calls
    assert out == {"ran": True, "captured": True, "measured": True,
                   "candidates": len(grid(P)), "accepted": True, "version": 11,
                   "net_wins": 3, "judged": 0, "covered_gaps": [4], "tuned_gaps": [4]}


def test_a_rejected_candidate_is_recorded_inactive_with_its_reasons():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("ab"))
    out = w()

    [(params, origin, active, measures)] = w.configs.added
    assert (params, origin, active) == (BEST, "growth", False)
    assert measures["net_wins"] == 2 and "net wins 2 < 3" in measures["reasons"]
    assert w.active.invalidated == 0
    assert (out["accepted"], out["measured"], out["version"]) == (False, True, 11)


def test_the_unjudged_passages_of_the_best_and_the_active_are_judged_together():
    qs = [gap_q(n) for n in "abcd"]
    verdicts = {**relevant("abc"), "d": {(1, "d"): "irrelevant"}}
    best_tops = {**wins("abc"), "q:d": [(1, "d"), (2, "n")]}
    # The active (and every other candidate) holds an unjudged passage too.
    w = world(qs, verdicts, best_tops, active_tops={"q:d": [(3, "m"), (2, "n")]})
    w()

    assert w.judge_search.calls == [(
        "question d", {"tune": "r1", "config": BEST.to_dict(), "active": P.to_dict(),
                       "unjudged_only": True},
        "tune", [(2, "n"), (3, "m")])]


def test_both_serving_through_different_unjudged_passages_is_no_win():
    # Judging only the best's passage would have made "a" the third win.
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("bc"), {**wins("bc"), "q:a": [(1, "x")]},
              active_tops={"q:a": [(2, "y")]},
              judge_search=FakeJudgeSearch({(1, "x"): "relevant", (2, "y"): "relevant"}))
    out = w(min_net_wins=3)

    assert [c[3] for c in w.judge_search.calls] == [[(1, "x"), (2, "y")]]
    [(params, _, active, measures)] = w.configs.added
    assert params == BEST and measures["net_wins"] == 2
    assert active is False and out["accepted"] is False


def test_a_win_through_a_judged_passage_is_checked_against_the_actives_unjudged_one():
    qs = [gap_q("a")]
    w = world(qs, {"a": {(1, "x"): "relevant"}}, {"q:a": [(1, "x")]},
              active_tops={"q:a": [(2, "y")]},
              judge_search=FakeJudgeSearch({(2, "y"): "relevant"}))
    w(min_net_wins=0)

    assert w.judge_search.calls[0][3] == [(2, "y")]
    [(_, _, _, measures)] = w.configs.added
    assert measures["net_wins"] == 0


def test_when_the_gold_already_rejects_the_best_no_judge_call_is_made():
    qs = [gold_q("g1")] + [served_q(f"s{i}") for i in range(4)]
    active = replayed(qs, ranks={"g1": 1})
    best_tops = {f"q:s{i}": [(1, f"s{i}")] for i in range(4)}
    # Two wins already judged make BEST the best; two unjudged could reach 3.
    measure = FakeMeasure(qs, {f"s{i}": {(1, f"s{i}"): "relevant"} for i in range(2)}, [4], {
        P.key(): active, BEST.key(): replayed(qs, best_tops, ranks={"g1": 3})},
        default=active)
    w = World(measure, [4], judge_search=FakeJudgeSearch(
        {(1, f"s{i}"): "relevant" for i in range(4)}))
    w(min_net_wins=3)

    assert w.judge_search.calls == []
    [(params, _, active_flag, measures)] = w.configs.added
    assert params == BEST and active_flag is False and measures["judged"] == 0
    assert "gold top-1 lost: 1 lost, 0 gained" in measures["reasons"]


def test_an_accepted_tune_stays_inactive_when_the_active_changed_meanwhile():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"))
    w.configs.now_active = 5                      # activated by hand during the run
    out = w()

    assert w.configs.expected == [2]
    [(params, _, active, measures)] = w.configs.added
    assert params == BEST and active is False
    assert measures["accepted"] is False and measures["reasons"] == [ACTIVE_CHANGED]
    assert out["accepted"] is False and w.active.invalidated == 0
    assert w.gaps.tuned_under == [(2, TODAY)]


def test_judging_stops_at_tune_judge_calls():
    qs = [gap_q("a")] + [served_q(f"s{i}") for i in range(5)]
    best_tops = {**wins("a"), **{f"q:s{i}": [(1, f"s{i}")] for i in range(5)}}
    w = world(qs, relevant("a"), best_tops)
    out = w(judge_calls=2)

    assert [c[0] for c in w.judge_search.calls] == ["question s0", "question s1"]
    assert out["judged"] == 2


def test_no_call_when_the_judge_cannot_change_the_verdict():
    qs = [served_q("s0"), served_q("s1")]
    tops = {"q:s0": [(1, "s0")], "q:s1": [(1, "s1")]}
    # Every configuration answers the same unjudged passages: net 0, potential 2.
    w = world(qs, {}, tops, active_tops=tops)
    w(min_net_wins=3)

    assert w.judge_search.calls == []
    [(_, _, active, measures)] = w.configs.added
    assert active is False and measures["judged"] == 0


def test_judging_follows_open_gaps_then_closed_gaps_then_served():
    qs = [served_q("s"), gap_q("c", state="closed", gap_id=5), gap_q("o"),
          gap_q("d", state="diagnosed", gap_id=6), gap_q("a")]
    best_tops = {**wins("a"), "q:s": [(1, "s")], "q:c": [(1, "c")], "q:o": [(1, "o")],
                 "q:d": [(1, "d")]}
    w = world(qs, relevant("a"), best_tops)
    w(min_net_wins=1)

    assert [c[0] for c in w.judge_search.calls] == [
        "question o", "question d", "question c", "question s"]


def test_newly_judged_relevant_passages_turn_into_wins():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("a"), wins("abc"),
              judge_search=FakeJudgeSearch({(1, "b"): "relevant", (1, "c"): "relevant"}))
    out = w()

    [(_, _, active, measures)] = w.configs.added
    assert active is True and measures["net_wins"] == 3 and measures["judged"] == 2
    assert out["accepted"] is True and out["judged"] == 2


def test_a_degraded_gold_table_rejects_the_candidate():
    qs = [gold_q("g1")] + [gap_q(n) for n in "abcde"]
    active = replayed(qs, ranks={"g1": 1})
    measure = FakeMeasure(qs, relevant("abcde"), [4], {
        P.key(): active,
        DENSE.key(): replayed(qs, ranks={"g1": 1}),
        LEXICAL.key(): replayed(qs, ranks={"g1": None}),
        BEST.key(): replayed(qs, wins("abcde"), ranks={"g1": 2}),
    }, default=active)
    w = World(measure, [4])
    w()

    [(params, _, active_flag, measures)] = w.configs.added
    assert params == BEST and active_flag is False
    assert measures["net_wins"] == 5
    assert measures["degradation"] == {"active": 0, "candidate": 1}
    assert "degradation 1 > 0" in measures["reasons"]
    assert measures["gold"] == {
        "active": {"top1": 1.0, "top3": 1.0, "recall": 1.0, "mrr": 1.0},
        "candidate": {"top1": 0.0, "top3": 1.0, "recall": 1.0, "mrr": 0.5}}
    assert measures["questions"] == {"gold": 1, "gap": 5, "served": 0}


def test_without_gold_questions_the_gold_measures_are_none_and_nothing_divides_by_zero():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"))
    w()

    [(_, _, active, measures)] = w.configs.added
    assert measures["gold"] == {"active": None, "candidate": None}
    assert measures["degradation"] == {"active": None, "candidate": None}
    assert active is True                      # an empty gold set is "not worse"


def test_a_closed_gap_question_that_loses_its_hit_rejects_the_candidate():
    qs = [gap_q(n) for n in "abcdef"] + [gap_q("z", state="closed", gap_id=5)]
    w = world(qs, relevant("abcdefz"), wins("abcdef"), active_tops={"q:z": [(1, "z")]})
    w()

    [(params, _, active, measures)] = w.configs.added
    assert params == BEST and active is False
    assert measures["net_wins"] == 5 and measures["closed_lost"] == ["q:z"]
    assert "closed gap questions lost: q:z" in measures["reasons"]


def test_a_failed_capture_records_nothing_and_counts_no_tune_attempt():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"))
    w.measure.capture_error = CaptureFailed("qdrant down")
    out = w()

    assert out == {"ran": True, "captured": False, "error": "qdrant down",
                   "accepted": False, "measured": False}
    assert w.configs.added == [] and w.gaps.tuned == [] and w.active.invalidated == 0


def test_a_failed_candidate_replay_records_nothing_and_counts_no_tune_attempt():
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"))
    w.measure.fail_keys = (BEST.key(),)
    out = w()

    assert (out["captured"], out["measured"], out["accepted"]) == (False, False, False)
    assert w.configs.added == [] and w.gaps.tuned == []


def test_a_failed_family_replay_judges_nothing_and_counts_nothing(monkeypatch):
    # With today's grid every family member was already replayed in step 3;
    # a member outside it reaches the late failure path, which comes before
    # any judging (the gold is decided first).
    outside = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.0}, 60,
                              0.05, 13)
    monkeypatch.setattr(tune_module, "family", lambda p: [p, outside])
    qs = [gold_q("g1"), gap_q("a")] + [served_q(f"s{i}") for i in range(3)]
    best_tops = {**wins("a"), **{f"q:s{i}": [(1, f"s{i}")] for i in range(3)}}
    w = world(qs, relevant("a"), best_tops)
    w.measure.fail_keys = (outside.key(),)
    out = w()

    assert out == {"ran": True, "captured": False, "error": "qdrant down",
                   "accepted": False, "measured": False}
    assert w.judge_search.calls == []
    assert w.configs.added == [] and w.gaps.tuned == [] and w.active.invalidated == 0


@pytest.mark.parametrize("accepted_wins", ["abc", "ab"])
def test_covered_gaps_get_one_tune_attempt_when_the_run_completes(accepted_wins):
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins(accepted_wins), covered=(4, 7), targets=(4, 7))
    out = w()

    assert w.gaps.tuned == [[4, 7]]
    # Counted under the version the run compared against, on the local day.
    assert w.gaps.tuned_under == [(2, TODAY)]
    assert out["covered_gaps"] == [4, 7] and out["tuned_gaps"] == [4, 7]


def test_a_covered_gap_that_is_not_a_tune_target_gets_no_tune_attempt():
    # Gap 7 is `missing` with no book attempt yet: covered, never a target.
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"), covered=(4, 7), targets=(4,))
    out = w()

    assert w.gaps.tuned == [[4]]
    assert out["covered_gaps"] == [4, 7] and out["tuned_gaps"] == [4]


def test_the_budget_running_out_keeps_the_verdicts_and_still_decides():
    qs = [gap_q("a")] + [served_q(f"s{i}") for i in range(3)]
    best_tops = {**wins("a"), **{f"q:s{i}": [(1, f"s{i}")] for i in range(3)}}
    w = world(qs, relevant("a"), best_tops,
              judge_search=FakeJudgeSearch({(1, "s0"): "relevant"}))
    out = w(limit=1)

    assert w.judge_search.judged == ["question s0"]
    assert out["budget_exhausted"] is True and out["judged"] == 1
    [(_, _, active, measures)] = w.configs.added
    assert measures["net_wins"] == 2 and measures["budget_exhausted"] is True
    assert active is False and w.gaps.tuned == [[4]]


@pytest.mark.parametrize("error", [AnnotatorUnavailable("quota"), JobCancelled("j")])
def test_quota_stops_the_job_and_records_no_config(error):
    qs = [gap_q("a")] + [served_q(f"s{i}") for i in range(3)]
    best_tops = {**wins("a"), **{f"q:s{i}": [(1, f"s{i}")] for i in range(3)}}
    w = world(qs, relevant("a"), best_tops, judge_search=FakeJudgeSearch(errors=[error]))
    with pytest.raises(type(error)):
        w()
    assert w.configs.added == [] and w.gaps.tuned == [] and w.active.invalidated == 0


def test_a_failed_judgement_is_counted_and_three_in_a_row_stop_the_job():
    qs = [gap_q("a")] + [served_q(f"s{i}") for i in range(5)]
    best_tops = {**wins("a"), **{f"q:s{i}": [(1, f"s{i}")] for i in range(5)}}
    once = world(qs, relevant("a"), best_tops,
                 judge_search=FakeJudgeSearch(errors=[RuntimeError("bad json")]))
    once(min_net_wins=1, judge_calls=3)
    [(_, _, _, measures)] = once.configs.added
    assert measures["judge_failed"] == 1 and measures["judged"] == 2

    w = world(qs, relevant("a"), best_tops,
              judge_search=FakeJudgeSearch(errors=[RuntimeError("bad json")] * 3))
    with pytest.raises(AnnotatorUnavailable):
        w(min_net_wins=1)
    assert len(w.judge_search.calls) == 3
    assert w.configs.added == [] and w.gaps.tuned == []


def test_without_a_stored_config_nothing_runs():
    w = world([gap_q("a")], active=FakeActive(P, None))
    assert w() == {"ran": False, "reason": "no search config"}
    assert w.measure.calls == []


def test_nothing_to_measure_changes_nothing():
    w = world([], covered=(), targets=(4,))
    assert w() == {"ran": True, "captured": True, "questions": 0, "accepted": False,
                   "measured": False}
    assert w.measure.calls == ["questions"]
    assert w.configs.added == [] and w.gaps.tuned == []


def test_an_active_config_without_candidates_changes_nothing():
    # One strategy alone: neither its weight nor k changes its order, so the
    # grid is empty.
    qs = [gap_q("a")]
    single = replayed(qs)
    measure = FakeMeasure(qs, {}, [4], {DENSE.key(): single}, default=single)
    w = World(measure, [4], active=FakeActive(DENSE, 2))
    out = w()

    assert out == {"ran": True, "captured": True, "candidates": 0, "covered_gaps": [4],
                   "accepted": False, "measured": False}
    assert w.configs.added == [] and w.gaps.tuned == []


class FakeProgress(NullProgress):
    def __init__(self):
        self.totals: list = []
        self.advanced = 0
        self.planned: list = []
        self.begun: list = []
        self.ended = 0

    def set_total(self, total):
        self.totals.append(total)

    def advance(self, amount=1):
        self.advanced += amount

    def plan(self, labels):
        self.planned.append(list(labels))

    def begin_stage(self, label, total=None):
        self.begun.append(label)

    def end_stage(self, summary=""):
        self.ended += 1


def test_the_run_counts_the_active_and_every_candidate_on_its_own_progress():
    progress = FakeProgress()
    qs = [gap_q(n) for n in "abc"]
    w = world(qs, relevant("abc"), wins("abc"), progress=progress)
    w()

    assert progress.totals == [1 + len(grid(P))]
    assert progress.advanced == 1 + len(grid(P))
    # The measure runs bound to the run's progress (and a fresh replay cache).
    assert w.measure.progress_seen == [progress]


@dataclass
class FakeTune:
    progress: object = field(default_factory=NullProgress)
    calls: list = field(default_factory=list)

    def __call__(self, judge, budget, min_net_wins, judge_calls, run_id="", origin="growth"):
        self.calls.append((self.progress, judge, budget, min_net_wins, judge_calls, run_id,
                           origin))
        return {"ran": True, "accepted": False}


class FakeSettings:
    def __init__(self, gs: GrowthSettings):
        self.gs = gs

    def get(self):
        return self.gs


def test_the_manual_job_owns_one_stage_and_its_own_budget():
    gs = GrowthSettings(max_llm_calls=40, tune_min_net_wins=4, tune_judge_calls=7)
    progress = FakeProgress()
    ledger = Ledger()
    tune = FakeTune()
    judges: list = []

    def judge_factory(settings):
        judges.append(settings)
        return JUDGE

    job = TuneSearchJob(tune, FakeSettings(gs), ledger, judge_factory, progress=progress)
    out = job("j7")

    assert TuneSearchJob.STAGES == ("1/1 tune",)
    assert progress.planned == [["1/1 tune"]] and progress.begun == ["1/1 tune"]
    assert progress.ended == 1
    assert out == {"ran": True, "accepted": False} and judges == [gs]
    [(bound, judge, spent, min_net_wins, judge_calls, run_id, origin)] = tune.calls
    assert bound is progress and judge is JUDGE
    assert (spent.ledger, spent.cycle_id, spent.limit) == (ledger, "j7", 40)
    assert (min_net_wins, judge_calls, run_id, origin) == (4, 7, "j7", "growth")
