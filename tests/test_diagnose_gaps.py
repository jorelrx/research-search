"""DiagnoseGaps: missing or misranked, judged over a wide pool outside the original top."""
from __future__ import annotations

from datetime import datetime

import pytest

from application.growth.budget import LlmBudget
from application.growth.diagnose_gaps import (GROW_RESERVE, MAX_JUDGED_PASSAGES,
                                              ORIGINAL_TOP, WIDE_FUSED_TOP, WIDE_PER_BOOK_TOP,
                                              DiagnoseGaps)
from domain.growth.budget import BudgetExhausted
from domain.chunking.fragment import Fragment
from domain.growth.diary import GrowthEvent, stage_events
from domain.growth.gaps import GapQuestion, GapSummary
from domain.growth.records import Hit, SearchRecord
from domain.retrieval.passage import Passage
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled


def passage(book_id: int, path: str) -> Passage:
    return Passage(fragment=Fragment(book_id=book_id, path=path, work_key="w", global_order=0,
                                     text=f"text {book_id}:{path}"),
                   score=0.5, book_title=f"Book {book_id}")


def summary(gap_id: int, label: str = "a gap") -> GapSummary:
    return GapSummary(id=gap_id, origin="demand", state="open", diagnosis=None, label=label,
                      distinct_questions=1, has_feedback=False,
                      created_at=datetime(2026, 11, 1), book_attempts=0)


def question(search_id: int, text: str, hits=()) -> GapQuestion:
    return GapQuestion(SearchRecord(question=text, params={"top": None},
                                    hits=[Hit(rank, b, p, 0.5, f"Book {b}")
                                          for rank, (b, p) in enumerate(hits, start=1)],
                                    took_ms=1, status=200, id=search_id), None)


class FakeGaps:
    def __init__(self, questions: dict[int, list[GapQuestion]]):
        self.by_gap = questions
        self.diagnoses: list[tuple[int, str, dict]] = []

    def to_diagnose(self):
        return [summary(g, f"gap {g}") for g in self.by_gap]

    def questions(self, gap_id):
        return list(self.by_gap[gap_id])

    def set_diagnosis(self, gap_id, diagnosis, evidence):
        self.diagnoses.append((gap_id, diagnosis, evidence))


class FakeSearch:
    """Answers by (question, books filter, top); `broken` questions warn on every strategy."""

    def __init__(self, answers=None, broken=(), raises=None, strategies=("dense", "lexical")):
        self.answers = answers or {}
        self.broken = set(broken)
        self.raises = raises or {}
        self.strategies = list(strategies)
        self.calls: list[tuple[str, tuple[int, ...], int | None]] = []

    def __call__(self, question, filters, top=None):
        key = (question, tuple(filters.books), top)
        self.calls.append(key)
        if question in self.raises:
            raise self.raises[question]
        if question in self.broken:
            return [], 0, [f"{s}: down" for s in self.strategies]
        passages = self.answers.get(key, [])
        return passages, len(passages), []


class FakeJudge:
    prompt_version = "j1"
    provider = "fake"
    model = "m"

    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.seen: list[tuple[str, list[str]]] = []
        self.sent = []

    def judge(self, question, passages):
        self.seen.append((question, [p.key for p in passages]))
        self.sent.append(passages)
        out = self.outcomes.pop(0) if self.outcomes else {}
        if isinstance(out, Exception):
            raise out
        verdicts = {p.key: "irrelevant" for p in passages}
        verdicts.update(out)
        return "partial", verdicts


class CountingLedger:
    def __init__(self):
        self.n = 0

    def llm_used(self, cycle_id):
        return self.n

    def add_llm_call(self, cycle_id, role):
        self.n += 1


def diagnose(gaps, search, judge, book_ids=(), limit=50, max_questions=5, progress=None):
    use_case = DiagnoseGaps(gaps, search, lambda: list(book_ids),
                            progress or NullProgress())
    ledger = CountingLedger()
    result = use_case(judge, LlmBudget(ledger, "c", limit), max_questions)
    return result, ledger


def test_the_constants_are_the_specified_ones() -> None:
    assert (ORIGINAL_TOP, WIDE_FUSED_TOP, WIDE_PER_BOOK_TOP, MAX_JUDGED_PASSAGES) == (8, 50, 8, 24)
    assert GROW_RESERVE == 15


def test_a_relevant_passage_outside_the_original_top_is_misranked() -> None:
    gaps = FakeGaps({7: [question(101, "q1", hits=[(1, "a")]), question(102, "q2")]})
    search = FakeSearch({("q1", (), 50): [passage(1, "a"), passage(2, "x")]})
    judge = FakeJudge([{"2:x": "relevant"}])
    result, _ = diagnose(gaps, search, judge)

    assert gaps.diagnoses == [(7, "misranked", {"relevant": ["2:x"], "questions": [101]})]
    assert judge.seen == [("q1", ["2:x"])]          # stopped asking after the first hit
    assert result == {"diagnosed": 1, "missing": 0, "misranked": 1, "failed": 0,
                      "diagnoses": [[7, "misranked"]]}


def test_no_relevant_passage_is_missing_after_every_question() -> None:
    qs = [question(100 + i, f"q{i}") for i in range(3)]
    answers = {(f"q{i}", (), 50): [passage(1, f"p{i}")] for i in range(3)}
    gaps = FakeGaps({7: qs})
    judge = FakeJudge()
    result, ledger = diagnose(gaps, FakeSearch(answers), judge, max_questions=2)

    assert [q for q, _ in judge.seen] == ["q0", "q1"]
    assert ledger.n == 2
    assert gaps.diagnoses == [(7, "missing", {"relevant": [], "questions": [100, 101]})]
    assert result == {"diagnosed": 1, "missing": 1, "misranked": 0, "failed": 0,
                      "diagnoses": [[7, "missing"]]}


def test_the_judge_never_sees_the_original_top_and_at_most_24() -> None:
    fused = [passage(1, f"p{i}") for i in range(60)]
    original = [(1, f"p{i}") for i in range(8)] + [(1, "p8"), (1, "p9")]  # 10 hits recorded
    gaps = FakeGaps({7: [question(101, "q", hits=original)]})
    judge = FakeJudge()
    diagnose(gaps, FakeSearch({("q", (), 50): fused}), judge)

    [(_, keys)] = judge.seen
    assert len(keys) == 24
    assert not {f"1:p{i}" for i in range(8)} & set(keys)
    # Only the first ORIGINAL_TOP hits are excluded: hits 9 and 10 can be judged.
    assert keys[:2] == ["1:p8", "1:p9"]


def test_each_book_is_searched_with_its_filter() -> None:
    gaps = FakeGaps({7: [question(101, "q")]})
    search = FakeSearch({("q", (12,), 8): [passage(12, "z")]})
    judge = FakeJudge()
    diagnose(gaps, search, judge, book_ids=[11, 12])

    assert sorted(search.calls) == sorted([("q", (), 50), ("q", (11,), 8), ("q", (12,), 8)])
    [sent] = judge.sent
    assert [(p.book_id, p.path, p.book_title, p.text) for p in sent] == [
        (12, "z", "Book 12", "text 12:z")]


def test_an_empty_pool_costs_no_call_and_is_missing() -> None:
    gaps = FakeGaps({7: [question(101, "q", hits=[(1, "a")])]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")]})   # only the original top
    judge = FakeJudge()
    result, ledger = diagnose(gaps, search, judge, book_ids=[1])

    assert judge.seen == [] and ledger.n == 0
    assert gaps.diagnoses == [(7, "missing", {"relevant": [], "questions": []})]
    assert result["missing"] == 1


def test_the_diagnosis_stops_at_the_grow_reserve_and_leaves_the_gap_open() -> None:
    """The last GROW_RESERVE calls belong to stage 5 (user requests, deferred
    checks): reaching them is not exhaustion, the cycle goes on to grow."""
    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")], ("r", (), 50): [passage(1, "b")]})
    judge = FakeJudge()
    result, ledger = diagnose(gaps, search, judge, limit=GROW_RESERVE + 1)

    assert [d[0] for d in gaps.diagnoses] == [7]
    assert ledger.n == 1
    assert result["reserved"] is True and "budget_exhausted" not in result
    assert ("r", (), 50) not in search.calls       # the stage stopped before the second gap


def test_a_gap_reaching_the_reserve_midway_stays_open() -> None:
    gaps = FakeGaps({7: [question(101, "q1"), question(102, "q2")]})
    search = FakeSearch({("q1", (), 50): [passage(1, "a")], ("q2", (), 50): [passage(1, "b")]})
    judge = FakeJudge()
    result, ledger = diagnose(gaps, search, judge, limit=GROW_RESERVE + 1)

    assert [q for q, _ in judge.seen] == ["q1"] and ledger.n == 1
    assert gaps.diagnoses == []                    # not `missing` on half the evidence
    assert result["reserved"] is True and result["diagnosed"] == 0


def test_a_budget_already_within_the_reserve_diagnoses_nothing() -> None:
    gaps = FakeGaps({7: [question(101, "q")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")]})
    judge = FakeJudge()
    result, ledger = diagnose(gaps, search, judge, limit=GROW_RESERVE)

    assert gaps.diagnoses == [] and judge.seen == [] and search.calls == []
    assert ledger.n == 0
    assert result["reserved"] is True and "budget_exhausted" not in result


def test_true_exhaustion_still_stops_the_stage_as_exhausted() -> None:
    class SpentElsewhere:
        """A budget whose last calls went to someone else between the check and the spend."""

        cycle_id = "c"

        def remaining(self):
            return GROW_RESERVE + 10

        def spend(self, role):
            raise BudgetExhausted("spent")

    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")], ("r", (), 50): [passage(1, "b")]})
    result = DiagnoseGaps(gaps, search, lambda: [])(FakeJudge(), SpentElsewhere(), 3)

    assert gaps.diagnoses == []
    assert result["budget_exhausted"] is True and "reserved" not in result
    assert ("r", (), 50) not in search.calls


def test_diagnosis_writes_nothing_to_the_search_log() -> None:
    class FakeLog:
        """The search_log behind the gap's questions."""

        def __init__(self):
            self.records = [question(101, "q").record]
            self.judgements = []

        def record(self, r):
            self.records.append(r)

        def add_judgement(self, j):
            self.judgements.append(j)

    log = FakeLog()

    class LoggedGaps(FakeGaps):
        def questions(self, gap_id):
            return [GapQuestion(r, None) for r in log.records]

    gaps = LoggedGaps({7: []})
    search = FakeSearch({("q", (), 50): [passage(2, "x")]})
    result, _ = diagnose(gaps, search, FakeJudge([{"2:x": "relevant"}]), book_ids=[2])

    assert result["misranked"] == 1                 # it searched and judged...
    assert [r.id for r in log.records] == [101]     # ...and wrote no search_log row
    assert log.judgements == []


def test_a_broken_search_leaves_the_gap_open_and_costs_no_call() -> None:
    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    search = FakeSearch({("r", (), 50): [passage(1, "b")]}, broken={"q"})
    judge = FakeJudge()
    result, ledger = diagnose(gaps, search, judge)

    assert [g for g, _, _ in gaps.diagnoses] == [8]   # 7 stays open for the next cycle
    assert [q for q, _ in judge.seen] == ["r"] and ledger.n == 1
    assert result == {"diagnosed": 1, "missing": 1, "misranked": 0, "failed": 1,
                      "diagnoses": [[8, "missing"]]}


def test_a_judge_failure_leaves_the_gap_open_and_counts_failed() -> None:
    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")], ("r", (), 50): [passage(1, "b")]})
    judge = FakeJudge([RuntimeError("bad json"), {}])
    result, _ = diagnose(gaps, search, judge)

    assert [g for g, _, _ in gaps.diagnoses] == [8]
    assert result["failed"] == 1 and result["missing"] == 1


def test_three_gaps_failing_in_a_row_stop_as_unavailable() -> None:
    gaps = FakeGaps({g: [question(g, f"q{g}")] for g in (1, 2, 3, 4)})
    search = FakeSearch({(f"q{g}", (), 50): [passage(1, f"p{g}")] for g in (1, 2, 3, 4)})
    judge = FakeJudge([RuntimeError("x")] * 4)
    with pytest.raises(AnnotatorUnavailable, match="3 gaps in a row"):
        diagnose(gaps, search, judge)
    assert len(judge.seen) == 3 and gaps.diagnoses == []


@pytest.mark.parametrize("exc", [AnnotatorUnavailable("quota"), JobCancelled("j")])
def test_quota_and_cancellation_propagate(exc) -> None:
    gaps = FakeGaps({7: [question(101, "q")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")]})
    with pytest.raises(type(exc)):
        diagnose(gaps, search, FakeJudge([exc]))
    assert gaps.diagnoses == []


def test_quota_after_one_diagnosis_carries_it_as_the_partial() -> None:
    """The first gap's diagnosis is written; quota on the second rises with
    the stage's result so far, so the cycle writes its `gap_diagnosed`."""
    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")], ("r", (), 50): [passage(1, "b")]})
    with pytest.raises(AnnotatorUnavailable) as raised:
        diagnose(gaps, search, FakeJudge([{}, AnnotatorUnavailable("quota")]))
    assert [g for g, _, _ in gaps.diagnoses] == [7]
    assert raised.value.partial["diagnoses"] == [[7, "missing"]]
    assert stage_events("diagnose", raised.value.partial) == [
        GrowthEvent("gap_diagnosed", gap_id=7, data={"diagnosis": "missing"})]


def test_three_failures_in_a_row_carry_the_partial_too() -> None:
    gaps = FakeGaps({g: [question(g, f"q{g}")] for g in (1, 2, 3, 4)})
    search = FakeSearch({(f"q{g}", (), 50): [passage(1, f"p{g}")] for g in (1, 2, 3, 4)})
    judge = FakeJudge([{}] + [RuntimeError("x")] * 3)
    with pytest.raises(AnnotatorUnavailable, match="3 gaps in a row") as raised:
        diagnose(gaps, search, judge)
    assert raised.value.partial["diagnoses"] == [[1, "missing"]]
    assert raised.value.partial["failed"] == 3


def test_a_cancellation_after_a_diagnosis_carries_it_as_the_partial() -> None:
    class CancelOnAdvance(NullProgress):
        def advance(self, amount=1):
            raise JobCancelled("stop")

    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")]})
    with pytest.raises(JobCancelled) as raised:
        diagnose(gaps, search, FakeJudge(), progress=CancelOnAdvance())
    assert raised.value.partial["diagnoses"] == [[7, "missing"]]


def test_progress_counts_gaps_and_names_each() -> None:
    class SpyProgress(NullProgress):
        def __init__(self):
            self.events = []

        def set_total(self, total):
            self.events.append(("total", total))

        def detail(self, text):
            self.events.append(("detail", text))

        def advance(self, amount=1):
            self.events.append(("advance",))

    progress = SpyProgress()
    gaps = FakeGaps({7: [question(101, "q")], 8: [question(102, "r")]})
    diagnose(gaps, FakeSearch(), FakeJudge(), progress=progress)
    assert progress.events == [("total", 2), ("detail", "gap 7"), ("advance",),
                               ("detail", "gap 8"), ("advance",)]


def test_the_diagnosis_resolves_the_search_once_per_question() -> None:
    """The fused pool and every per-book pool of one question run under one
    configuration: the base is resolved once, and the resolved search answers."""

    class Resolvable:
        strategies = ["dense", "lexical"]

        def __init__(self, resolved):
            self.resolved = resolved
            self.resolves = 0

        def resolve(self):
            self.resolves += 1
            return self.resolved

        def __call__(self, question, filters, top=None):
            raise AssertionError("the base search is never called directly")

    qs = [question(100 + i, f"q{i}") for i in range(2)]
    resolved = FakeSearch({(f"q{i}", (), 50): [passage(1, f"p{i}")] for i in range(2)})
    base = Resolvable(resolved)
    diagnose(FakeGaps({7: qs}), base, FakeJudge(), book_ids=[11, 12])

    assert base.resolves == 2                           # two questions, six searches
    assert len(resolved.calls) == 6


def test_the_diagnoses_are_listed_by_gap() -> None:
    gaps = FakeGaps({4: [question(101, "q")]})
    search = FakeSearch({("q", (), 50): [passage(2, "x")]})
    result, _ = diagnose(gaps, search, FakeJudge([{"2:x": "relevant"}]))
    assert result["diagnoses"] == [[4, "misranked"]]


def test_only_the_diagnoses_written_are_listed() -> None:
    """A gap left open (the reserve reached on its second question) is not listed."""
    gaps = FakeGaps({4: [question(101, "q")], 5: [question(102, "r1"), question(103, "r2")]})
    search = FakeSearch({("q", (), 50): [passage(1, "a")], ("r1", (), 50): [passage(1, "b")],
                         ("r2", (), 50): [passage(1, "c")]})
    result, _ = diagnose(gaps, search, FakeJudge(), limit=GROW_RESERVE + 2)
    assert result["diagnoses"] == [[4, "missing"]] and result["reserved"] is True


def test_no_gap_lists_no_diagnosis() -> None:
    result, _ = diagnose(FakeGaps({}), FakeSearch(), FakeJudge())
    assert result["diagnoses"] == []
