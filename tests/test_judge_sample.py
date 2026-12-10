from datetime import datetime

import pytest

from application.growth.judge_sample import JudgeSample
from domain.growth.records import Hit, Judgement, SearchRecord
from shared.exceptions import AnnotatorUnavailable


class FakeLog:
    def __init__(self, records):
        self.records = records
        self.judgements: list[Judgement] = []

    def to_judge(self, limit, prompt_version, since):
        return self.records[:limit]

    def add_judgement(self, j):
        self.judgements.append(j)


class FakePassages:
    def __init__(self, texts):
        self.texts = texts

    def text_of(self, book_id, path):
        return self.texts.get((book_id, path))


class FakeJudge:
    prompt_version = "j1"
    provider = "fake"
    model = "m"

    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls = []

    def judge(self, question, passages):
        self.calls.append((question, passages))
        out = self.outcomes.pop(0) if self.outcomes else "served"
        if isinstance(out, Exception):
            raise out
        return out, {p.key: "relevant" for p in passages}


def rec(i, hits=True):
    h = [Hit(1, 1, f"p{i}", 0.9, "Book")] if hits else []
    return SearchRecord(question=f"q{i}", params={}, hits=h, took_ms=1, status=200, id=i)


TEXTS = {(1, f"p{i}"): f"text {i}" for i in range(10)}
SINCE = datetime(2026, 1, 1)


def run(records, judge, texts=TEXTS):
    log = FakeLog(records)
    result = JudgeSample(log, FakePassages(texts))(judge, 20, SINCE)
    return log, result


def test_each_record_is_judged_and_stored():
    log, r = run([rec(1), rec(2)], FakeJudge(["served", "partial"]))
    assert len(log.judgements) == 2
    assert (r["judged"], r["served"], r["partial"], r["unserved"], r["failed"]) == (2, 1, 1, 0, 0)
    j = log.judgements[0]
    assert (j.provider, j.model, j.prompt_version) == ("fake", "m", "j1")
    assert j.passages == {"1:p1": "relevant"}


def test_an_empty_search_is_unserved_without_calling_the_judge():
    judge = FakeJudge()
    log, r = run([rec(1, hits=False)], judge)
    assert judge.calls == []
    assert log.judgements[0] == Judgement(1, "unserved", {}, "j1", "rule", "")
    assert r["unserved"] == 1


def test_a_vanished_passage_is_left_out_of_the_prompt():
    r1 = rec(1)
    r1.hits.append(Hit(2, 1, "gone", 0.5, "Book"))
    judge = FakeJudge()
    run([r1], judge)
    assert [p.path for p in judge.calls[0][1]] == ["p1"]


def test_all_passages_vanished_is_unserved_without_judge():
    judge = FakeJudge()
    log, _ = run([rec(1)], judge, texts={})
    assert judge.calls == []
    assert log.judgements[0].provider == "rule"


def test_three_failures_in_a_row_stop_as_unavailable():
    judge = FakeJudge([RuntimeError("x")] * 3)
    with pytest.raises(AnnotatorUnavailable, match="3 searches in a row failed to judge"):
        run([rec(1), rec(2), rec(3), rec(4)], judge)


def test_a_success_resets_the_failure_streak():
    e = RuntimeError("x")
    judge = FakeJudge([e, e, "served", e, e])
    log, r = run([rec(i) for i in range(1, 6)], judge)
    assert r["failed"] == 4 and r["judged"] == 1 and len(log.judgements) == 1


def test_quota_failure_propagates():
    judge = FakeJudge([AnnotatorUnavailable("quota")])
    with pytest.raises(AnnotatorUnavailable, match="quota"):
        run([rec(1)], judge)


class CountingLedger:
    def __init__(self):
        self.n = 0

    def llm_used(self, cycle_id):
        return self.n

    def add_llm_call(self, cycle_id, role):
        self.n += 1


def test_the_budget_stops_the_sample_and_says_so():
    from application.growth.budget import LlmBudget
    judge = FakeJudge()
    ledger = CountingLedger()
    log = FakeLog([rec(1), rec(2), rec(3)])
    result = JudgeSample(log, FakePassages(TEXTS))(judge, 20, SINCE, LlmBudget(ledger, "c", 2))
    assert result["judged"] == 2
    assert result["budget_exhausted"] is True
    assert len(judge.calls) == 2
    assert ledger.n == 2


def test_a_rule_judgement_spends_no_budget():
    from application.growth.budget import LlmBudget
    judge = FakeJudge()
    ledger = CountingLedger()
    log = FakeLog([rec(1, hits=False)])
    result = JudgeSample(log, FakePassages(TEXTS))(judge, 20, SINCE, LlmBudget(ledger, "c", 0))
    assert (result["judged"], result["unserved"]) == (1, 1)
    assert "budget_exhausted" not in result
    assert ledger.n == 0 and judge.calls == []


def test_one_path_in_two_books_is_two_passages():
    r1 = rec(1)
    r1.hits.append(Hit(2, 2680, "p1", 0.5, "Other book"))
    judge = FakeJudge()
    log, _ = run([r1], judge, texts={**TEXTS, (2680, "p1"): "other text"})
    sent = judge.calls[0][1]
    assert [(p.book_id, p.path, p.book_title, p.text) for p in sent] == [
        (1, "p1", "Book", "text 1"), (2680, "p1", "Other book", "other text")]
    assert log.judgements[0].passages == {"1:p1": "relevant", "2680:p1": "relevant"}
