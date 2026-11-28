"""CheckGap: rerun a gap's questions after a book came in, and decide closure."""
from __future__ import annotations

import pytest

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from domain.chunking.fragment import Fragment
from domain.growth.gaps import GapQuestion
from domain.growth.records import Hit, SearchRecord
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage
from shared.exceptions import AnnotatorUnavailable

GAP, ATTEMPT = 4, 9


def passage(book_id: int, path: str) -> Passage:
    return Passage(fragment=Fragment(book_id=book_id, path=path, work_key="w", global_order=0,
                                     text="some text"), score=0.5, book_title=f"Book {book_id}")


def question(search_id: int, text: str, feedback: str | None = None) -> GapQuestion:
    return GapQuestion(SearchRecord(question=text, params={}, hits=[Hit(1, 1, "old", 0.1)],
                                    took_ms=5, status=200, id=search_id), feedback)


class FakeGaps:
    def __init__(self, questions, tune_attempts=None):
        self._questions = questions
        self._tune_attempts = dict(tune_attempts or {})
        self.states = []

    def tune_attempts(self, gap_id):
        return self._tune_attempts.get(gap_id, 0)

    def questions(self, gap_id):
        assert gap_id == GAP
        return list(self._questions)

    def set_state(self, gap_id, state):
        self.states.append((gap_id, state))


class FakeBooks:
    def __init__(self):
        self.checked = []
        # Whether each check counted toward the attempt's deferrals.
        self.counted = []

    def check_attempt(self, attempt_id, outcome, served, total, count_deferral=True):
        self.checked.append((attempt_id, outcome, served, total))
        self.counted.append(count_deferral)


class FakeLog:
    """Rerun ids start at 100, away from the original searches' ids."""

    def __init__(self):
        self.records = []
        self.judgements = []

    def record(self, r):
        r.id = 100 + len(self.records)
        self.records.append(r)
        return r.id

    def get(self, search_id):
        return next((r for r in self.records if r.id == search_id), None)

    def add_judgement(self, j):
        self.judgements.append(j)


class FakePassages:
    def text_of(self, book_id, path):
        return f"text of {book_id}:{path}"


class FakeSearch:
    def __init__(self, passages=(passage(11, "1.p1"),), warnings=(),
                 strategies=("dense", "lexical")):
        self.passages = list(passages)
        self.warnings = list(warnings)
        self.strategies = list(strategies)
        self.calls = []

    def __call__(self, question, filters, top=None):
        self.calls.append((question, filters, top))
        return self.passages, len(self.passages), self.warnings


class FakeJudge:
    prompt_version = "j1"
    provider = "fake"
    model = "m"

    def __init__(self, *verdicts):
        self.verdicts = list(verdicts)
        self.calls = []

    def judge(self, question, passages):
        self.calls.append(question)
        verdict = self.verdicts.pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        return verdict, {p.key: "relevant" for p in passages}


class CountingLedger:
    def __init__(self):
        self.n = 0

    def llm_used(self, cycle_id):
        return self.n

    def add_llm_call(self, cycle_id, role):
        self.n += 1


def check_gap(questions, search=None, tune_attempts=None):
    log = FakeLog()
    search = search or FakeSearch()
    gaps, books = FakeGaps(questions, tune_attempts), FakeBooks()
    use_case = CheckGap(gaps, books, search, RecordSearch(log), log,
                        JudgeSample(log, FakePassages()))
    return use_case, gaps, books, log, search


def budget(limit=10):
    return LlmBudget(CountingLedger(), "c", limit)


def test_a_majority_served_closes_the_gap():
    use_case, gaps, books, log, search = check_gap(
        [question(1, "a"), question(2, "b"), question(3, "c")])
    judge = FakeJudge("served", "served", "served")

    out = use_case(GAP, judge, budget(), ATTEMPT)

    assert out == {"outcome": "closed", "served": 2, "total": 3, "judged": 2}
    assert judge.calls == ["a", "b"]                 # stopped once a majority was served
    assert gaps.states == [(GAP, "closed")]
    assert books.checked == [(ATTEMPT, "closed", 2, 3)]


def test_a_client_useful_counts_as_served_without_a_search():
    use_case, gaps, books, log, search = check_gap(
        [question(1, "kept", "useful"), question(2, "b", "useless"), question(3, "c")])

    out = use_case(GAP, FakeJudge("served", "served"), budget(), ATTEMPT)

    assert out["outcome"] == "closed" and out["served"] == 2 and out["judged"] == 1
    assert [q for q, _f, _t in search.calls] == ["b"]
    assert books.checked == [(ATTEMPT, "closed", 2, 3)]


def test_reruns_are_recorded_as_rerun_with_the_gap_and_judged():
    use_case, gaps, books, log, search = check_gap([question(7, "what is virtue?")])

    use_case(GAP, FakeJudge("served"), budget(), ATTEMPT)

    assert search.calls == [("what is virtue?", Filters(), None)]
    [rerun] = log.records
    assert (rerun.question, rerun.origin, rerun.status) == ("what is virtue?", "rerun", 200)
    assert rerun.params == {"top": None, "gap_id": GAP, "attempt_id": ATTEMPT, "of": 7}
    assert [(h.book_id, h.path) for h in rerun.hits] == [(11, "1.p1")]
    [j] = log.judgements
    assert (j.search_id, j.verdict) == (rerun.id, "served")


def test_a_majority_unserved_leaves_the_gap_open():
    use_case, gaps, books, log, search = check_gap(
        [question(1, "a"), question(2, "b"), question(3, "c")])

    out = use_case(GAP, FakeJudge("unserved", "partial", "served"), budget(), ATTEMPT)

    assert out == {"outcome": "open", "served": 0, "total": 3, "judged": 2}
    assert gaps.states == []
    assert books.checked == [(ATTEMPT, "open", 0, 3)]


def test_the_budget_running_out_defers_the_check():
    use_case, gaps, books, log, search = check_gap(
        [question(1, "a"), question(2, "b"), question(3, "c")])
    judge = FakeJudge("served", "served", "served")

    out = use_case(GAP, judge, budget(0), ATTEMPT)

    assert out == {"outcome": "deferred", "served": 0, "total": 3, "judged": 0,
                   "budget_exhausted": True}
    assert judge.calls == [] and log.judgements == []
    assert books.checked == [(ATTEMPT, "deferred", 0, 3)]
    assert books.counted == [False]     # quota never moves it toward deferred_out
    assert gaps.states == []


def test_a_broken_rerun_defers_the_check_and_is_not_recorded_as_200():
    search = FakeSearch(passages=(), warnings=["dense: down", "lexical: down"])
    use_case, gaps, books, log, _ = check_gap(
        [question(1, "a"), question(2, "b"), question(3, "c")], search)
    judge = FakeJudge("served", "served", "served")

    out = use_case(GAP, judge, budget(), ATTEMPT)

    assert out["outcome"] == "deferred" and "budget_exhausted" not in out
    assert [r.status for r in log.records] == [503]   # stopped at the first broken rerun
    assert judge.calls == [] and log.judgements == []
    assert books.checked == [(ATTEMPT, "deferred", 0, 3)]
    assert books.counted == [True]
    assert gaps.states == []


def test_a_judge_failure_leaves_that_question_without_a_verdict():
    use_case, gaps, books, log, search = check_gap(
        [question(1, "a"), question(2, "b"), question(3, "c")])

    out = use_case(GAP, FakeJudge(ValueError("malformed"), "served", "unserved"),
                   budget(), ATTEMPT)

    assert out == {"outcome": "deferred", "served": 1, "total": 3, "judged": 2}
    assert books.checked == [(ATTEMPT, "deferred", 1, 3)]
    assert books.counted == [True]


def test_a_quota_failure_defers_the_check_and_stops_the_job():
    use_case, gaps, books, log, search = check_gap([question(1, "a"), question(2, "b")])

    with pytest.raises(AnnotatorUnavailable):
        use_case(GAP, FakeJudge(AnnotatorUnavailable("usage limit")), budget(), ATTEMPT)

    assert books.checked == [(ATTEMPT, "deferred", 0, 2)]
    assert books.counted == [False]


def test_settle_waits_for_a_tune_at_the_limit():
    use_case, gaps, *_ = check_gap([])
    assert use_case.settle(GAP, 3, 3) == "open" and gaps.states == []


def test_settle_is_stuck_at_the_limit_after_a_tune():
    use_case, gaps, *_ = check_gap([], tune_attempts={GAP: 1})
    assert use_case.settle(GAP, 2, 3) == "open" and use_case.settle(GAP, 3, 3) == "stuck"
    assert gaps.states == [(GAP, "stuck")]


def test_a_check_without_an_attempt_records_no_attempt():
    use_case, gaps, books, log, search = check_gap(
        [question(1, "a"), question(2, "b"), question(3, "c")])

    out = use_case(GAP, FakeJudge("served", "served"), budget(), None)

    assert out == {"outcome": "closed", "served": 2, "total": 3, "judged": 2}
    assert gaps.states == [(GAP, "closed")]
    assert books.checked == []
    assert log.records[0].params == {"top": None, "gap_id": GAP, "attempt_id": None, "of": 1}


def test_a_quota_failure_in_a_check_without_an_attempt_records_no_attempt():
    use_case, gaps, books, log, search = check_gap([question(1, "a"), question(2, "b")])

    with pytest.raises(AnnotatorUnavailable):
        use_case(GAP, FakeJudge(AnnotatorUnavailable("usage limit")), budget(), None)

    assert books.checked == []
