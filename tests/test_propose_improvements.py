"""`ProposeImprovements`: one proposal per stuck gap and per book the coverage
gate refused, drafted by the writer within the budget, mirrored to markdown
without ever failing on the mirror."""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from application.growth.budget import LlmBudget
from application.growth.propose import MAX_DRAFTS_PER_CYCLE, ProposeImprovements
from domain.growth.books import Attempt
from domain.growth.gaps import GapSummary
from domain.growth.improvements import KIND_FILES, Improvement
from shared.exceptions import AnnotatorUnavailable, JobCancelled

T0 = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
SUGGESTION = "s src/application/retrieval/search_acervo.py"


def summary(gap_id: int, state: str = "stuck") -> GapSummary:
    return GapSummary(gap_id, "demand", state, "missing", f"gap {gap_id}", 1, False, T0, 3, 1)


def detail(gap_id: int) -> dict:
    return {"id": gap_id, "state": "stuck", "label": f"gap {gap_id}", "origin": "demand",
            "diagnosis": "misranked", "book_attempts": 0, "tune_attempts": 3,
            "evidence": {}, "questions": [], "attempts": []}


def refusal(attempt_id: int, book_id: int, gap_id: int,
            error: str = "coverage 61.5% below 90%. Send ...") -> Attempt:
    return Attempt(gap_id, book_id, "demand", "failed", "fits", (), ("q",), "c1",
                   id=attempt_id, error=error)


class FakeGaps:
    def __init__(self, stuck=(), details=None, raising=()):
        self.stuck = [summary(i) for i in stuck]
        self.details = details if details is not None else {i: detail(i) for i in stuck}
        self.raising = set(raising)

    def measured(self, states):
        assert states == ("stuck",)
        return list(self.stuck)

    def get(self, gap_id):
        if gap_id in self.raising:
            raise RuntimeError("postgres went away")
        return self.details.get(gap_id)


class FakeBooks:
    def __init__(self, refusals=()):
        self.refusals = list(refusals)

    def coverage_refusals(self):
        return list(self.refusals)


class FakeStore:
    """In memory; one row per gap and per `(book_id, kind)`, like the table.
    `undrafted` orders by `draft_failures`, then age (here, the id)."""

    def __init__(self):
        self.rows: dict[int, Improvement] = {}
        self.drafts: list[tuple] = []
        self.limits: list[int] = []
        self.failures: dict[int, int] = {}

    def add(self, imp):
        if imp.gap_id is not None and imp.gap_id in self.gap_ids():
            return None
        if imp.book_id is not None and (imp.book_id, imp.kind) in self.book_kinds():
            return None
        new_id = len(self.rows) + 1
        row = replace(imp, id=new_id, created_at=T0, updated_at=T0)
        self.rows[new_id] = row
        return row

    def get(self, improvement_id):
        return self.rows.get(improvement_id)

    def list(self, status, limit):
        rows = [r for r in self.rows.values() if status is None or r.status == status]
        return sorted(rows, key=lambda r: -r.id)[:limit]

    def undrafted(self, limit):
        self.limits.append(limit)
        return [r for r in sorted(self.rows.values(),
                                  key=lambda r: (self.failures.get(r.id, 0), r.id))
                if not r.drafted][:limit]

    def add_draft_failure(self, improvement_id):
        self.failures[improvement_id] = self.failures.get(improvement_id, 0) + 1

    def set_draft(self, improvement_id, diagnosis, suggestion, prompt_version, provider, model):
        self.drafts.append((improvement_id, diagnosis, suggestion, prompt_version, provider, model))
        row = self.rows.get(improvement_id)
        if row is None:
            return None
        row = replace(row, diagnosis=diagnosis, suggestion=suggestion, drafted=True,
                      prompt_version=prompt_version, provider=provider, model=model)
        self.rows[improvement_id] = row
        return row

    def decide(self, improvement_id, status, note):
        row = self.rows.get(improvement_id)
        if row is None:
            return None
        row = replace(row, status=status if status is not None else row.status,
                      note=note if note is not None else row.note)
        self.rows[improvement_id] = row
        return row

    def gap_ids(self):
        return {r.gap_id for r in self.rows.values() if r.gap_id is not None}

    def book_kinds(self):
        return {(r.book_id, r.kind) for r in self.rows.values() if r.book_id is not None}


class FakeMirror:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.written: list[Improvement] = []

    def write(self, imp):
        if self.error is not None:
            raise self.error
        self.written.append(imp)
        return f"docs/melhorias/{imp.id}.md"


class FakeWriter:
    """Each call takes the next outcome: a (diagnosis, suggestion) pair or an exception."""
    prompt_version = "p1"
    provider = "fake"
    model = "m"

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls: list[tuple] = []

    def draft(self, kind, title, evidence, files):
        self.calls.append((kind, title, evidence, files))
        outcome = self.outcomes.pop(0) if self.outcomes else ("d", SUGGESTION)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeLedger:
    def __init__(self):
        self.calls: list[tuple] = []

    def llm_used(self, cycle_id):
        return len(self.calls)

    def add_llm_call(self, cycle_id, role):
        self.calls.append((cycle_id, role))


class FakeProgress:
    def __init__(self):
        self.events: list[tuple] = []

    def detail(self, text):
        self.events.append(("detail", text))

    def advance(self, n=1):
        self.events.append(("advance", n))

    def set_total(self, total):
        self.events.append(("set_total", total))

    def begin_stage(self, *a, **k):
        self.events.append(("begin_stage",))

    def end_stage(self, *a, **k):
        self.events.append(("end_stage",))


def propose(gaps=None, books=None, store=None, mirror=None, **kw):
    return ProposeImprovements(gaps or FakeGaps(), books or FakeBooks(), store or FakeStore(),
                               mirror or FakeMirror(), **kw)


def budget(limit: int = 100) -> tuple[LlmBudget, FakeLedger]:
    ledger = FakeLedger()
    return LlmBudget(ledger, "c1", limit), ledger


def with_undrafted(store: FakeStore, n: int) -> list[Improvement]:
    return [store.add(Improvement(kind="retrieval", title=f"t{i}", evidence={"i": i}, gap_id=100 + i))
            for i in range(n)]


# collect ---------------------------------------------------------------------

def test_every_stuck_gap_without_a_proposal_gets_one():
    store, mirror = FakeStore(), FakeMirror()
    store.add(Improvement(kind="other", title="earlier", evidence={}, gap_id=5))
    added = propose(FakeGaps(stuck=[4, 5]), store=store, mirror=mirror).collect()
    assert [i.gap_id for i in added] == [4]
    assert added[0].kind == "retrieval" and added[0].title.startswith("Lacuna 4 sem saída")
    assert [i.gap_id for i in mirror.written] == [4]
    assert sorted(store.gap_ids()) == [4, 5]


def test_collect_twice_writes_one_row_per_gap():
    store, mirror = FakeStore(), FakeMirror()
    p = propose(FakeGaps(stuck=[4]), store=store, mirror=mirror)
    assert len(p.collect()) == 1
    assert p.collect() == []
    assert [r.gap_id for r in store.rows.values()] == [4]
    assert len(mirror.written) == 1


def test_a_coverage_refusal_gets_a_parsing_proposal_once_per_book():
    books = FakeBooks([refusal(3, 77, 4), refusal(5, 77, 6),
                       refusal(7, 78, 4, error="book 78 has no indexable fragments")])
    store = FakeStore()
    added = propose(books=books, store=store).collect()
    assert [(i.book_id, i.kind, i.gap_id) for i in added] == [(77, "parsing", None)]
    assert added[0].evidence["attempt_id"] == 3
    assert store.book_kinds() == {(77, "parsing")}
    assert propose(books=books, store=store).collect() == []


def test_a_gap_that_vanished_is_skipped():
    store, mirror = FakeStore(), FakeMirror()
    added = propose(FakeGaps(stuck=[4], details={}), store=store, mirror=mirror).collect()
    assert added == [] and store.rows == {} and mirror.written == []


def test_a_failing_source_does_not_stop_the_others(caplog):
    store = FakeStore()
    gaps = FakeGaps(stuck=[4, 5], raising=[4])
    books = FakeBooks([refusal(3, 77, 4)])
    with caplog.at_level(logging.WARNING):
        added = propose(gaps, books, store).collect()
    assert [(i.gap_id, i.book_id) for i in added] == [(5, None), (None, 77)]
    assert "postgres went away" in caplog.text


def test_a_cancelled_collect_stops():
    class CancellingGaps(FakeGaps):
        def get(self, gap_id):
            raise JobCancelled("stop")

    with pytest.raises(JobCancelled):
        propose(CancellingGaps(stuck=[4])).collect()


# draft -----------------------------------------------------------------------

def test_drafting_writes_the_draft_and_mirrors_it():
    store, mirror = FakeStore(), FakeMirror()
    p = propose(FakeGaps(stuck=[4]), store=store, mirror=mirror)
    [row] = p.collect()
    writer = FakeWriter(("d", SUGGESTION))
    b, ledger = budget()
    out = p.draft(writer, b)
    assert store.drafts == [(row.id, "d", SUGGESTION, "p1", "fake", "m")]
    assert writer.calls == [(row.kind, row.title, row.evidence, KIND_FILES[row.kind])]
    assert [i.id for i in out["drafted"]] == [row.id] and out["drafted"][0].drafted
    assert out["failed"] == 0 and "budget_exhausted" not in out
    assert [(i.id, i.drafted) for i in mirror.written] == [(row.id, False), (row.id, True)]
    assert ledger.calls == [("c1", "writer")]


def test_drafts_report_with_detail_and_advance_only():
    store = FakeStore()
    with_undrafted(store, 2)
    progress = FakeProgress()
    b, _ = budget()
    propose(store=store, progress=progress).draft(FakeWriter(), b)
    assert {e[0] for e in progress.events} == {"detail", "advance"}
    assert [e for e in progress.events if e[0] == "advance"] == [("advance", 1)] * 2


def test_the_budget_running_out_leaves_the_rest_undrafted():
    store = FakeStore()
    rows = with_undrafted(store, 3)
    writer = FakeWriter()
    b, ledger = budget(limit=1)
    out = propose(store=store).draft(writer, b)
    assert [i.id for i in out["drafted"]] == [rows[0].id]
    assert out["budget_exhausted"] is True and len(writer.calls) == 1
    assert [r.id for r in store.rows.values() if not r.drafted] == [rows[1].id, rows[2].id]
    assert ledger.calls == [("c1", "writer")]


def test_quota_in_the_writer_keeps_the_row_undrafted():
    store, mirror = FakeStore(), FakeMirror()
    first, second = with_undrafted(store, 2)
    writer = FakeWriter(("d", SUGGESTION), AnnotatorUnavailable("usage limit"))
    b, _ = budget()
    with pytest.raises(AnnotatorUnavailable) as info:
        propose(store=store, mirror=mirror).draft(writer, b)
    assert store.rows[first.id].drafted is True
    assert store.rows[second.id].drafted is False
    # What was drafted before the quota stays written, mirrored and reported.
    assert [i.id for i in mirror.written] == [first.id]
    assert [i.id for i in info.value.partial["drafted"]] == [first.id]
    assert info.value.partial["failed"] == 0


def test_a_cancelled_draft_keeps_the_row_undrafted():
    store = FakeStore()
    [row] = with_undrafted(store, 1)
    b, _ = budget()
    with pytest.raises(JobCancelled):
        propose(store=store).draft(FakeWriter(JobCancelled("stop")), b)
    assert store.rows[row.id].drafted is False and store.drafts == []


def test_three_malformed_drafts_in_a_row_end_the_drafting_quietly(caplog):
    """Not quota: the stage ends its drafts, counted in `failed` and logged,
    and nothing rises (the cycle does not fail)."""
    store = FakeStore()
    rows = with_undrafted(store, 4)
    writer = FakeWriter(ValueError("no file"), ValueError("no file"), ValueError("no file"))
    b, _ = budget()
    with caplog.at_level(logging.WARNING):
        out = propose(store=store).draft(writer, b)
    assert out == {"drafted": [], "failed": 3}
    assert len(writer.calls) == 3
    assert all(not store.rows[r.id].drafted for r in rows) and store.drafts == []
    assert store.failures == {rows[0].id: 1, rows[1].id: 1, rows[2].id: 1}
    assert "3 drafts in a row failed" in caplog.text


def test_poisoned_rows_at_the_head_let_the_newer_rows_be_drafted_next_cycle():
    """Three rows the writer can never draft are the oldest: the first cycle
    stops on them, the second drafts the newer rows first, and neither fails."""

    class PoisonedWriter(FakeWriter):
        def draft(self, kind, title, evidence, files):
            self.calls.append(title)
            if title in {"t0", "t1", "t2"}:
                raise ValueError("improvement writer reply is malformed: no file")
            return "d", SUGGESTION

    store = FakeStore()
    rows = with_undrafted(store, 5)
    writer = PoisonedWriter()
    first = propose(store=store).draft(writer, budget()[0])
    assert first == {"drafted": [], "failed": 3} and writer.calls == ["t0", "t1", "t2"]

    writer.calls.clear()
    second = propose(store=store).draft(writer, budget()[0])
    assert writer.calls == ["t3", "t4", "t0", "t1", "t2"]
    assert [i.id for i in second["drafted"]] == [rows[3].id, rows[4].id]
    assert second["failed"] == 3
    assert store.failures == {rows[0].id: 2, rows[1].id: 2, rows[2].id: 2}


def test_a_failure_count_that_cannot_be_stored_never_fails_the_drafts(caplog):
    class BrokenCount(FakeStore):
        def add_draft_failure(self, improvement_id):
            raise RuntimeError("postgres went away")

    store = BrokenCount()
    first, second = with_undrafted(store, 2)
    writer = FakeWriter(ValueError("malformed"), ("d", SUGGESTION))
    with caplog.at_level(logging.WARNING):
        out = propose(store=store).draft(writer, budget()[0])
    assert out["failed"] == 1 and [i.id for i in out["drafted"]] == [second.id]
    assert "postgres went away" in caplog.text


def test_one_malformed_draft_is_counted_and_the_next_is_written(caplog):
    store = FakeStore()
    first, second = with_undrafted(store, 2)
    writer = FakeWriter(ValueError("cites no file"), ("d", SUGGESTION))
    b, _ = budget()
    with caplog.at_level(logging.WARNING):
        out = propose(store=store).draft(writer, b)
    assert out["failed"] == 1 and [i.id for i in out["drafted"]] == [second.id]
    assert store.rows[first.id].drafted is False and store.rows[second.id].drafted is True
    assert "cites no file" in caplog.text


def test_a_success_resets_the_failure_streak():
    store = FakeStore()
    with_undrafted(store, 5)
    writer = FakeWriter(ValueError("x"), ValueError("x"), ("d", SUGGESTION),
                        ValueError("x"), ValueError("x"))
    b, _ = budget()
    out = propose(store=store).draft(writer, b)
    assert out["failed"] == 4 and len(out["drafted"]) == 1


def test_at_most_ten_drafts_per_cycle():
    store = FakeStore()
    with_undrafted(store, 12)
    writer = FakeWriter()
    b, ledger = budget()
    out = propose(store=store).draft(writer, b)
    assert MAX_DRAFTS_PER_CYCLE == 10
    assert store.limits == [10] and len(writer.calls) == 10 and len(out["drafted"]) == 10
    assert len(ledger.calls) == 10


def test_a_mirror_failure_never_fails_the_proposal(caplog):
    store = FakeStore()
    p = propose(FakeGaps(stuck=[4]), FakeBooks([refusal(3, 77, 4)]), store,
                FakeMirror(PermissionError("read-only")))
    b, _ = budget()
    with caplog.at_level(logging.WARNING):
        added = p.collect()
        out = p.draft(FakeWriter(), b)
    assert len(added) == 2 and len(store.rows) == 2
    assert len(out["drafted"]) == 2 and all(r.drafted for r in store.rows.values())
    assert caplog.text.count("mirror not written") == 4
    assert "read-only" in caplog.text


# decide ----------------------------------------------------------------------

def test_a_decision_is_stored_and_mirrored():
    store, mirror = FakeStore(), FakeMirror()
    [row] = with_undrafted(store, 1)
    p = propose(store=store, mirror=mirror)
    decided = p.decide(row.id, "accepted", "ok")
    assert (decided.status, decided.note) == ("accepted", "ok")
    assert (store.rows[row.id].status, store.rows[row.id].note) == ("accepted", "ok")
    assert [(i.id, i.status) for i in mirror.written] == [(row.id, "accepted")]
    assert p.decide(999, "dismissed", None) is None
    assert len(mirror.written) == 1


def test_a_decision_with_a_broken_mirror_is_still_stored(caplog):
    store = FakeStore()
    [row] = with_undrafted(store, 1)
    p = propose(store=store, mirror=FakeMirror(OSError("disk full")))
    with caplog.at_level(logging.WARNING):
        decided = p.decide(row.id, None, "later")
    assert decided.note == "later" and store.rows[row.id].note == "later"
    assert "mirror not written" in caplog.text
