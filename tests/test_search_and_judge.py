"""SearchAndJudge: the broken-search rule and search -> record -> judge -> store."""
from __future__ import annotations

import pytest

from application.growth.budget import LlmBudget
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from application.growth.search_and_judge import JudgedSearch, SearchAndJudge, search_is_broken
from domain.chunking.fragment import Fragment
from domain.growth.budget import BudgetExhausted
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage


def passage(book_id: int, path: str, text: str = "some text") -> Passage:
    return Passage(fragment=Fragment(book_id=book_id, path=path, work_key="w", global_order=0,
                                     text=text), score=0.5, book_title=f"Book {book_id}")


class FakeLog:
    def __init__(self, fail_record: bool = False):
        self.fail_record = fail_record
        self.records = []
        self.judgements = []

    def record(self, r):
        if self.fail_record:
            raise RuntimeError("postgres down")
        r.id = len(self.records) + 1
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
    def __init__(self, passages=(), warnings=(), strategies=("dense", "lexical")):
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

    def __init__(self, verdict="served"):
        self.verdict = verdict
        self.calls = []

    def judge(self, question, passages):
        self.calls.append((question, passages))
        return self.verdict, {p.key: "relevant" for p in passages}


class CountingLedger:
    def __init__(self):
        self.n = 0

    def llm_used(self, cycle_id):
        return self.n

    def add_llm_call(self, cycle_id, role):
        self.n += 1


def helper(search, log):
    return SearchAndJudge(search, RecordSearch(log), log, JudgeSample(log, FakePassages()))


@pytest.mark.parametrize("passages, warnings, strategies, broken", [
    ([], ["dense: down", "lexical: down"], ["dense", "lexical"], True),
    ([], ["dense: down"], ["dense", "lexical"], False),       # one strategy still answered
    ([], [], ["dense", "lexical"], False),                    # nothing matched: a coverage fact
    ([passage(1, "a")], ["dense: down", "lexical: down"], ["dense", "lexical"], False),
    ([], [], [], False),                                      # no warnings is never broken
])
def test_broken_means_every_strategy_warned_and_nothing_came_back(
        passages, warnings, strategies, broken) -> None:
    assert search_is_broken(passages, warnings, strategies) is broken


def test_the_sequence_records_with_the_given_origin_and_stores_the_judgement() -> None:
    log = FakeLog()
    search = FakeSearch([passage(1, "a"), passage(2, "x")])
    judge = FakeJudge("served")
    out = helper(search, log)("what is virtue?", {"top": None, "gap_id": 4}, "rerun",
                              judge, LlmBudget(CountingLedger(), "c", 5))

    assert search.calls == [("what is virtue?", Filters(), None)]
    [rec] = log.records
    assert (rec.question, rec.origin, rec.status, rec.params) == (
        "what is virtue?", "rerun", 200, {"top": None, "gap_id": 4})
    assert [(h.book_id, h.path) for h in rec.hits] == [(1, "a"), (2, "x")]
    assert [p.key for p in judge.calls[0][1]] == ["1:a", "2:x"]
    [j] = log.judgements
    assert (j.search_id, j.verdict, j.passages) == (rec.id, "served",
                                                    {"1:a": "relevant", "2:x": "relevant"})
    assert out == JudgedSearch(passages=search.passages, broken=False, search_id=rec.id,
                               record=rec, judgement=j)


def test_a_broken_search_is_recorded_as_503_and_never_judged() -> None:
    log = FakeLog()
    search = FakeSearch(warnings=["dense: down", "lexical: down"])
    judge = FakeJudge()
    ledger = CountingLedger()
    out = helper(search, log)("q", {"top": None}, "invented", judge, LlmBudget(ledger, "c", 5))

    assert out.broken is True and out.judgement is None
    assert [(r.status, r.origin) for r in log.records] == [(503, "invented")]
    assert judge.calls == [] and log.judgements == [] and ledger.n == 0


def test_an_unrecorded_search_is_not_judged() -> None:
    log = FakeLog(fail_record=True)
    judge = FakeJudge()
    out = helper(FakeSearch([passage(1, "a")]), log)("q", {}, "rerun", judge,
                                                      LlmBudget(CountingLedger(), "c", 5))
    assert (out.broken, out.search_id, out.record, out.judgement) == (False, None, None, None)
    assert judge.calls == [] and log.judgements == []


def test_an_exhausted_budget_propagates_after_the_search_was_recorded() -> None:
    log = FakeLog()
    judge = FakeJudge()
    with pytest.raises(BudgetExhausted):
        helper(FakeSearch([passage(1, "a")]), log)("q", {}, "rerun", judge,
                                                    LlmBudget(CountingLedger(), "c", 0))
    assert len(log.records) == 1
    assert judge.calls == [] and log.judgements == []


def test_judge_passages_records_the_given_passages_and_judges_them() -> None:
    log = FakeLog()
    judge = FakeJudge("partial")
    ledger = CountingLedger()
    search = FakeSearch()
    given = [passage(3, "1.p2"), passage(4, "2.p1")]
    params = {"tune": "r1", "config": {"strategies": ["dense"]}, "unjudged_only": True}
    out = helper(search, log).judge_passages("what is virtue?", params, "tune", given,
                                             judge, LlmBudget(ledger, "c", 5))

    assert search.calls == []                            # nothing is searched
    [rec] = log.records
    assert (rec.question, rec.origin, rec.status, rec.took_ms, rec.params,
            rec.config_version) == ("what is virtue?", "tune", 200, 0, params, None)
    assert [(h.book_id, h.path) for h in rec.hits] == [(3, "1.p2"), (4, "2.p1")]
    assert len(judge.calls) == 1 and ledger.n == 1
    assert [p.key for p in judge.calls[0][1]] == ["3:1.p2", "4:2.p1"]
    [j] = log.judgements
    assert (j.search_id, j.verdict, j.passages) == (
        rec.id, "partial", {"3:1.p2": "relevant", "4:2.p1": "relevant"})
    assert out == JudgedSearch(passages=given, broken=False, search_id=rec.id,
                               record=rec, judgement=j)
