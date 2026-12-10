"""InventQuestions: invent questions from the catalogue, search and judge each,
and turn only the unserved ones into `invented` gaps."""
from __future__ import annotations

import pytest

from application.growth.budget import LlmBudget
from application.growth.invent_questions import InventQuestions
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from domain.chunking.fragment import Fragment
from domain.growth.budget import BudgetExhausted
from domain.retrieval.passage import Passage
from shared.exceptions import AnnotatorUnavailable

CATALOGUE = ["Ethics — Spinoza, Benedictus de — Ethics", "Meno — Plato — Virtue"]


def passage(book_id: int, path: str) -> Passage:
    return Passage(fragment=Fragment(book_id=book_id, path=path, work_key="w", global_order=0,
                                     text="some text"), score=0.5, book_title=f"Book {book_id}")


class FakeLog:
    def __init__(self):
        self.records = []
        self.judgements = []

    def record(self, r):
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
    """Every question finds one passage, except those listed as broken."""

    strategies = ("dense", "lexical")

    def __init__(self, broken=()):
        self.broken = set(broken)
        self.calls = []

    def __call__(self, question, filters, top=None):
        self.calls.append(question)
        if question in self.broken:
            return [], 0, ["dense: down", "lexical: down"]
        return [passage(1, "a")], 1, []


class FakeJudge:
    prompt_version = "j1"
    provider = "fake"
    model = "m"

    def __init__(self, verdicts):
        self.verdicts = verdicts
        self.calls = []

    def judge(self, question, passages):
        self.calls.append(question)
        verdict = self.verdicts[question]
        if isinstance(verdict, Exception):
            raise verdict
        return verdict, {p.key: "irrelevant" for p in passages}


class FakeInventor:
    prompt_version = "q1"
    provider = "fake"
    model = "m"

    def __init__(self, questions):
        self.questions = questions
        self.calls = []

    def invent(self, catalogue, count):
        self.calls.append((catalogue, count))
        return list(self.questions)


class FakeGroupGaps:
    def __init__(self, outcomes=()):
        self.outcomes = list(outcomes)
        self.placed = []

    def place(self, record, min_score, origin="demand"):
        self.placed.append((record.question, record.origin, min_score, origin))
        return self.outcomes.pop(0) if self.outcomes else "created"


class RoleLedger:
    def __init__(self):
        self.roles = []

    def llm_used(self, cycle_id):
        return len(self.roles)

    def add_llm_call(self, cycle_id, role):
        self.roles.append(role)


def invent_questions(log, search, group_gaps):
    return InventQuestions(search, RecordSearch(log), log, JudgeSample(log, FakePassages()),
                           group_gaps, lambda: list(CATALOGUE))


def test_only_unserved_invented_questions_become_invented_gaps() -> None:
    log, group = FakeLog(), FakeGroupGaps(["created", "assigned"])
    judge = FakeJudge({"a?": "unserved", "b?": "served", "c?": "partial", "d?": "unserved"})
    out = invent_questions(log, FakeSearch(), group)(
        FakeInventor(["a?", "b?", "c?", "d?"]), judge, LlmBudget(RoleLedger(), "c", 10),
        count=4, min_score=0.8)

    assert [(r.question, r.origin, r.status) for r in log.records] == [
        ("a?", "invented", 200), ("b?", "invented", 200), ("c?", "invented", 200),
        ("d?", "invented", 200)]
    assert [(j.search_id, j.verdict) for j in log.judgements] == [
        (1, "unserved"), (2, "served"), (3, "partial"), (4, "unserved")]
    assert group.placed == [("a?", "invented", 0.8, "invented"),
                            ("d?", "invented", 0.8, "invented")]
    assert out == {"invented": 4, "unserved": 2, "created": 1, "assigned": 1,
                   "broken": 0, "failed": 0}


def test_inventing_spends_one_inventor_call() -> None:
    ledger = RoleLedger()
    inventor = FakeInventor(["a?", "b?"])
    invent_questions(FakeLog(), FakeSearch(), FakeGroupGaps())(
        inventor, FakeJudge({"a?": "served", "b?": "served"}), LlmBudget(ledger, "c", 10),
        count=2, min_score=0.8)

    assert inventor.calls == [(CATALOGUE, 2)]
    # One inventor call, spent before anything else; the judge pays its own.
    assert ledger.roles == ["inventor", "judge", "judge"]


def test_a_broken_invented_search_is_skipped() -> None:
    log, group = FakeLog(), FakeGroupGaps()
    judge = FakeJudge({"a?": "unserved", "b?": "unserved"})
    out = invent_questions(log, FakeSearch(broken={"a?"}), group)(
        FakeInventor(["a?", "b?"]), judge, LlmBudget(RoleLedger(), "c", 10),
        count=2, min_score=0.8)

    # Recorded as the 503 it was, never judged, never a gap.
    assert [(r.question, r.status) for r in log.records] == [("a?", 503), ("b?", 200)]
    assert judge.calls == ["b?"]
    assert group.placed == [("b?", "invented", 0.8, "invented")]
    assert (out["broken"], out["unserved"], out["created"]) == (1, 1, 1)


def test_an_exhausted_budget_rises_out_of_inventing() -> None:
    inventor = FakeInventor(["a?"])
    with pytest.raises(BudgetExhausted):
        invent_questions(FakeLog(), FakeSearch(), FakeGroupGaps())(
            inventor, FakeJudge({"a?": "unserved"}), LlmBudget(RoleLedger(), "c", 0),
            count=1, min_score=0.8)
    assert inventor.calls == []

    log, group = FakeLog(), FakeGroupGaps()
    with pytest.raises(BudgetExhausted):
        # The inventor's call fits; the judge's does not.
        invent_questions(log, FakeSearch(), group)(
            FakeInventor(["a?"]), FakeJudge({"a?": "unserved"}), LlmBudget(RoleLedger(), "c", 1),
            count=1, min_score=0.8)
    assert len(log.records) == 1 and log.judgements == [] and group.placed == []


def test_a_failed_judgement_is_counted_and_three_in_a_row_stop_inventing() -> None:
    log, group = FakeLog(), FakeGroupGaps()
    judge = FakeJudge({"a?": ValueError("malformed"), "b?": "unserved"})
    out = invent_questions(log, FakeSearch(), group)(
        FakeInventor(["a?", "b?"]), judge, LlmBudget(RoleLedger(), "c", 10),
        count=2, min_score=0.8)
    assert (out["failed"], out["unserved"]) == (1, 1)
    assert group.placed == [("b?", "invented", 0.8, "invented")]

    bad = FakeJudge({q: ValueError("malformed") for q in ("a?", "b?", "c?", "d?")})
    with pytest.raises(AnnotatorUnavailable):
        invent_questions(FakeLog(), FakeSearch(), FakeGroupGaps())(
            FakeInventor(["a?", "b?", "c?", "d?"]), bad, LlmBudget(RoleLedger(), "c", 10),
            count=4, min_score=0.8)
    assert bad.calls == ["a?", "b?", "c?"]
