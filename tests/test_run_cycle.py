"""`RunGrowthCycle`: seven stages in order, one LLM budget per cycle, every stage's
diary under the cycle id, close and propose always, the mind last."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pytest

from application.growth.diary import GrowthDiary
from application.growth.run_cycle import STAGES, RunGrowthCycle
from domain.growth.diary import GrowthEvent
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind, JobState
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled, QuotaExhausted

NOW = datetime(2026, 11, 28, 3, 0)


class RecordingProgress(NullProgress):
    def __init__(self):
        self.calls: list[tuple] = []
        self.notes: list[str] = []

    def plan(self, labels):
        self.calls.append(("plan", tuple(labels)))

    def begin_stage(self, label, total=None):
        self.calls.append(("begin_stage", label))

    def end_stage(self, summary=""):
        self.calls.append(("end_stage",))

    def note(self, text):
        self.notes.append(text)


# `dataclasses.replace` copies `calls` by reference, so the clone the cycle
# runs appends to the list the test holds.
@dataclass
class FakeImport:
    calls: list = field(default_factory=list)
    progress: object = None
    done: bool = False

    def already_imported(self):
        return self.done

    def __call__(self, unanswered_lines, bad_answer_lines):
        self.calls.append((unanswered_lines, bad_answer_lines, self.progress))
        return {"imported": 1, "skipped": 0, "failed": 0}


@dataclass
class FakeJudgeSample:
    calls: list = field(default_factory=list)
    progress: object = None
    error: Exception | None = None
    exhausted: bool = False

    def __call__(self, judge, limit, since, budget=None):
        self.calls.append((judge, limit, since, budget, self.progress))
        if self.error:
            raise self.error
        if self.exhausted:
            return {"judged": 2, "budget_exhausted": True}
        return {"judged": limit}


@dataclass
class FakeGroup:
    calls: list = field(default_factory=list)
    progress: object = None
    out: dict | None = None
    error: Exception | None = None

    def __call__(self, min_score):
        self.calls.append((min_score, self.progress))
        if self.error:
            raise self.error
        return dict(self.out or {"assigned": 0, "created": 1})


@dataclass
class FakeDiagnose:
    calls: list = field(default_factory=list)
    progress: object = None
    exhausted: bool = False
    reserved: bool = False
    extra: dict = field(default_factory=dict)
    error: Exception | None = None

    def __call__(self, judge, budget, max_questions):
        self.calls.append((judge, budget, max_questions, self.progress))
        if self.error:
            raise self.error
        out = {"diagnosed": 1, "missing": 1, "misranked": 0, "failed": 0, **self.extra}
        if self.exhausted:
            out["budget_exhausted"] = True
        if self.reserved:
            out["reserved"] = True
        return out


@dataclass
class FakeGrow:
    calls: list = field(default_factory=list)
    progress: object = None
    exhausted: bool = False

    def __call__(self, gs, librarian, inventor, judge, budget, cycle_number):
        self.calls.append((gs, librarian, inventor, judge, budget, cycle_number,
                           self.progress))
        if self.exhausted:
            return {"launched": [], "budget_exhausted": True}
        return {"launched": [11]}


# The tune's own result inside the stage result; unmeasured, so the default
# tune stage writes no diary.
TUNED = {"ran": True, "captured": False, "measured": False, "accepted": False}
ACCEPTED = {"ran": True, "captured": True, "measured": True, "accepted": True, "version": 3,
            "covered_gaps": [4]}


@dataclass
class FakeTuneGaps:
    calls: list = field(default_factory=list)
    progress: object = None
    out: dict | None = None

    def __call__(self, gs, judge, budget, run_id):
        self.calls.append((gs, judge, budget, run_id, self.progress))
        return dict(self.out or {"ran": True, "stuck": [], "closed": [], "tune": TUNED})


CLOSED = {"rechecked": 0, "closed": [], "deferred": [], "failed": 0,
          "improvements": {"written": [], "drafted": [], "failed": 0}}


@dataclass
class FakeClose:
    calls: list = field(default_factory=list)
    progress: object = None
    out: dict | None = None
    error: Exception | None = None

    def __call__(self, judge, writer, budget, tune):
        self.calls.append((judge, writer, budget, tune, self.progress))
        if self.error:
            raise self.error
        return dict(self.out or CLOSED)


class FakeEvents:
    """A `GrowthEventStore`; `log`, when given, is shared with the progress
    recorder so the order of diary writes and stages is visible."""

    def __init__(self, error: Exception | None = None, log: list | None = None):
        self.saved: list[tuple] = []
        self.attempts = 0
        self.error = error
        self.log = log

    def add(self, cycle_id, events):
        self.attempts += 1
        if self.error:
            raise self.error
        self.saved.append((cycle_id, list(events)))
        if self.log is not None:
            self.log.append(("diary", cycle_id))
        return len(events)


class FakeLedger:
    def __init__(self, cycles=6, used=None):
        self.cycles = cycles
        self.used = used or {}
        self.numbers: dict[str, int] = {}

    def next_cycle(self):
        self.cycles += 1
        return self.cycles

    def cycle_number(self, cycle_id):
        if cycle_id not in self.numbers:
            self.numbers[cycle_id] = self.next_cycle()
        return self.numbers[cycle_id]

    def llm_used(self, cycle_id):
        return self.used.get(cycle_id, 0)


class FakeJobs:
    def __init__(self, queued_mind=False):
        self.enqueued: list[tuple] = []
        self.queries: list[tuple] = []
        self.queued_mind = queued_mind

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        self.queries.append((limit, state, kind))
        return ["queued-mind"] if self.queued_mind and kind == JobKind.GROWTH_MIND else []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "mind-1" if kind == JobKind.GROWTH_MIND else "analysis-1"


def _followers(cycle_id="j9"):
    """What every cycle queues last: the day's analysis, then the mind."""
    return [(JobKind.GAP_ANALYSIS, None, {"cycle_id": cycle_id}),
            (JobKind.GROWTH_MIND, None, {"cycle_id": cycle_id})]


class FakeStore:
    def __init__(self, gs: GrowthSettings):
        self.gs = gs
        self.reads = 0

    def get(self):
        self.reads += 1
        return self.gs


def _cycle(gs=None, progress=None, judge_error=None, imported=False, reads=None,
           judge_exhausted=False, diagnose_exhausted=False, queued_mind=False,
           ledger=None, diagnose_reserved=False, grow_exhausted=False, events=None,
           group=None, tune=None, close=None, diagnose_extra=None):
    built = []
    reads = [] if reads is None else reads
    cycle = RunGrowthCycle(
        import_backlog=FakeImport(done=imported),
        judge_sample=FakeJudgeSample(error=judge_error, exhausted=judge_exhausted),
        group_gaps=FakeGroup(out=group), settings=FakeStore(gs or GrowthSettings()),
        judge_factory=lambda s: built.append(s) or "judge",
        read_backlog=lambda: reads.append(1) or (["u"], ["b"]), now=lambda: NOW,
        diagnose_gaps=FakeDiagnose(exhausted=diagnose_exhausted, reserved=diagnose_reserved,
                                   extra=diagnose_extra or {}),
        grow_books=FakeGrow(exhausted=grow_exhausted),
        ledger=ledger or FakeLedger(),
        librarian_factory=lambda s: ("librarian", s),
        inventor_factory=lambda s: ("inventor", s),
        jobs=FakeJobs(queued_mind),
        tune_gaps=FakeTuneGaps(out=tune),
        close_and_propose=close or FakeClose(),
        writer_factory=lambda s: ("writer", s),
        diary=GrowthDiary(events if events is not None else FakeEvents()),
        progress=progress or NullProgress())
    return cycle, built


def test_the_cycle_runs_seven_stages_in_order():
    progress = RecordingProgress()
    gs = GrowthSettings()
    cycle, _ = _cycle(gs, progress=progress, ledger=FakeLedger(used={"j9": 4}))
    result = cycle(cycle_id="j9")
    assert STAGES == ("1/7 import backlog", "2/7 judge sample", "3/7 group gaps",
                      "4/7 diagnose", "5/7 grow", "6/7 tune", "7/7 close and propose")
    assert progress.calls == [
        ("plan", STAGES),
        ("begin_stage", "1/7 import backlog"), ("end_stage",),
        ("begin_stage", "2/7 judge sample"), ("end_stage",),
        ("begin_stage", "3/7 group gaps"), ("end_stage",),
        ("begin_stage", "4/7 diagnose"), ("end_stage",),
        ("begin_stage", "5/7 grow"), ("end_stage",),
        ("begin_stage", "6/7 tune"), ("end_stage",),
        ("begin_stage", "7/7 close and propose"), ("end_stage",),
    ]
    (got_gs, judge, budget, run_id, reporter), = cycle.tune_gaps.calls
    assert (got_gs, judge, run_id, reporter) == (gs, "judge", "j9", progress)
    # The cycle's one budget, keyed by its job.
    assert budget is cycle.grow_books.calls[0][4] and budget.cycle_id == "j9"
    assert cycle.tune_gaps.progress is None          # the container's instance
    # Stage 7: the cycle's judge, a writer built from the settings read once,
    # the same budget, and the tune's own result.
    (c_judge, writer, c_budget, tune, c_reporter), = cycle.close_and_propose.calls
    assert (c_judge, writer, tune, c_reporter) == ("judge", ("writer", gs), TUNED, progress)
    assert c_budget is budget
    assert cycle.close_and_propose.progress is None  # the container's instance
    assert result == {
        "cycle": 7,
        "backlog": {"imported": 1, "skipped": 0, "failed": 0},
        "judge": {"judged": 20}, "gaps": {"assigned": 0, "created": 1},
        "diagnose": {"diagnosed": 1, "missing": 1, "misranked": 0, "failed": 0},
        "grow": {"launched": [11]},
        "tune": {"ran": True, "stuck": [], "closed": [], "tune": TUNED},
        "close": CLOSED,
        "budget": {"limit": 80, "used": 4},
        "analysis_job_id": "analysis-1",
        "mind_job_id": "mind-1",
    }
    assert progress.notes == []
    assert cycle.settings.reads == 1


def test_the_use_cases_inside_report_to_the_cycles_reporter():
    progress = RecordingProgress()
    cycle, _ = _cycle(GrowthSettings(gap_merge_score=0.7), progress=progress)
    cycle()
    assert cycle.import_backlog.calls == [(["u"], ["b"], progress)]
    assert cycle.judge_sample.calls[0][4] is progress
    assert cycle.group_gaps.calls == [(0.7, progress)]
    assert cycle.diagnose_gaps.calls[0][3] is progress
    assert cycle.grow_books.calls[0][6] is progress
    # The container's instances keep their own reporter.
    assert cycle.import_backlog.progress is None
    assert cycle.diagnose_gaps.progress is None and cycle.grow_books.progress is None


def test_the_judge_limit_is_capped_by_the_llm_budget():
    cycle, _ = _cycle(GrowthSettings(judge_sample=20, max_llm_calls=5))
    cycle()
    (judge, limit, since, budget, _progress), = cycle.judge_sample.calls
    assert (judge, limit) == ("judge", 5)
    assert since == NOW - timedelta(hours=24)
    assert budget.limit == 5


def test_the_judge_is_built_once_from_the_current_settings_and_serves_every_stage():
    gs = GrowthSettings(judge_provider="lm-studio", judge_model="m")
    cycle, built = _cycle(gs)
    cycle()
    assert built == [gs]
    assert cycle.judge_sample.calls[0][0] == "judge"
    assert cycle.diagnose_gaps.calls[0][0] == "judge"
    assert cycle.grow_books.calls[0][3] == "judge"


def test_the_budget_is_keyed_by_the_cycle_job():
    gs = GrowthSettings(max_llm_calls=33, diagnose_questions=4)
    cycle, _ = _cycle(gs)
    cycle(cycle_id="j9")
    (_judge, budget, max_questions, _progress), = cycle.diagnose_gaps.calls
    assert (budget.cycle_id, budget.limit, max_questions) == ("j9", 33, 4)
    # One budget for the whole cycle: the judge and the grow stage spend the same.
    assert cycle.judge_sample.calls[0][3] is budget
    assert cycle.grow_books.calls[0][4] is budget


def test_a_cycle_without_a_job_keys_its_budget_by_the_cycle_number():
    cycle, _ = _cycle(ledger=FakeLedger(cycles=41))
    result = cycle()
    assert cycle.diagnose_gaps.calls[0][1].cycle_id == "cycle-42"
    assert result["cycle"] == 42


def test_resumed_cycle_keeps_its_number():
    """A resumed job runs the cycle again under the same id: it keeps its
    number (and so the inventor's cadence) instead of taking the next one."""
    cycle, _ = _cycle(ledger=FakeLedger(cycles=6))
    first = cycle(cycle_id="job-a")
    second = cycle(cycle_id="job-a")
    assert first["cycle"] == second["cycle"] == 7
    assert cycle(cycle_id="job-b")["cycle"] == 8


def test_the_grow_stage_gets_the_roles_built_from_the_settings_and_the_cycle_number():
    gs = GrowthSettings(librarian_provider="lm-studio", inventor_model="x")
    cycle, _ = _cycle(gs, ledger=FakeLedger(cycles=2))
    cycle()
    (got_gs, librarian, inventor, _j, _b, number, _p), = cycle.grow_books.calls
    assert got_gs is gs
    assert librarian == ("librarian", gs) and inventor == ("inventor", gs)
    assert number == 3


def test_budget_exhausted_in_the_judge_skips_the_rest_and_still_enqueues_the_mind():
    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress, judge_exhausted=True)
    result = cycle(cycle_id="j9")
    assert cycle.group_gaps.calls == []
    assert cycle.diagnose_gaps.calls == [] and cycle.grow_books.calls == []
    # The tune still runs, with judging disabled (final review, M7).
    [(tune_gs, *_)] = cycle.tune_gaps.calls
    assert tune_gs.tune_judge_calls == 0
    assert result["note"] == "budget exhausted"
    assert progress.notes == ["budget exhausted"]
    assert result["judge"] == {"judged": 2, "budget_exhausted": True}
    assert "diagnose" not in result and "grow" not in result
    assert result["tune"]["ran"] is True
    assert progress.calls[-6:] == [("begin_stage", "2/7 judge sample"), ("end_stage",),
                                   ("begin_stage", "6/7 tune"), ("end_stage",),
                                   ("begin_stage", "7/7 close and propose"), ("end_stage",)]
    assert cycle.jobs.enqueued == _followers()
    assert result["mind_job_id"] == "mind-1"


def test_budget_exhausted_in_the_diagnosis_skips_the_grow_stage():
    # True exhaustion only: a diagnosis stopping at GROW_RESERVE reports
    # `reserved`, and the grow stage runs (below).
    cycle, _ = _cycle(diagnose_exhausted=True)
    result = cycle(cycle_id="j9")
    assert cycle.grow_books.calls == []
    assert [c[0].tune_judge_calls for c in cycle.tune_gaps.calls] == [0]
    assert result["note"] == "budget exhausted"
    assert result["diagnose"]["budget_exhausted"] is True
    assert result["mind_job_id"] == "mind-1"


def test_budget_exhausted_in_the_grow_stage_runs_the_tune_without_judging():
    gs = GrowthSettings(tune_judge_calls=15, tune_min_net_wins=4)
    cycle, _ = _cycle(gs, grow_exhausted=True)
    result = cycle(cycle_id="j9")
    assert len(cycle.grow_books.calls) == 1
    [(tune_gs, judge, budget, run_id, _)] = cycle.tune_gaps.calls
    assert tune_gs.tune_judge_calls == 0 and tune_gs.tune_min_net_wins == 4
    assert gs.tune_judge_calls == 15                     # the settings are untouched
    assert result["note"] == "budget exhausted" and result["tune"]["ran"] is True
    assert cycle.jobs.enqueued == _followers()
    assert result["mind_job_id"] == "mind-1"


def test_a_diagnosis_stopping_at_the_reserve_lets_the_grow_stage_run():
    cycle, _ = _cycle(diagnose_reserved=True)
    result = cycle(cycle_id="j9")
    assert len(cycle.grow_books.calls) == 1
    assert result["diagnose"]["reserved"] is True and result["grow"] == {"launched": [11]}
    assert "note" not in result


def test_the_reserve_left_by_the_diagnosis_serves_a_user_gap():
    """The real DiagnoseGaps and GrowBooks over one budget: a backlog of open
    gaps cannot starve a user's request of the librarian calls it needs."""
    from application.growth.diagnose_gaps import GROW_RESERVE, DiagnoseGaps
    from application.growth.grow_books import GrowBooks
    from test_diagnose_gaps import FakeGaps as DiagnoseStore
    from test_diagnose_gaps import FakeJudge, FakeSearch, passage, question
    from test_grow_books import World, gap, row

    class Ledger:
        def __init__(self):
            self.calls: dict[str, int] = {}

        def next_cycle(self):
            return 7

        def cycle_number(self, cycle_id):
            return 7

        def llm_used(self, cycle_id):
            return sum(self.calls.values())

        def add_llm_call(self, cycle_id, role):
            self.calls[role] = self.calls.get(role, 0) + 1

        def last_invented(self):
            return 7

        def set_last_invented(self, cycle):
            raise AssertionError("the inventor's turn has not come")

    # Five open gaps that would each take a judge call: more than the budget
    # leaves above the reserve.
    open_gaps = {g: [question(100 + g, f"q{g}")] for g in range(1, 6)}
    answers = {(f"q{g}", (), 50): [passage(1, f"p{g}")] for g in range(1, 6)}
    world = World(queue=[gap(9, origin="user")], rows={"virtue": [row(11), row(12)]})
    ledger = Ledger()
    gs = GrowthSettings(max_llm_calls=GROW_RESERVE + 2, daily_limit=0)
    cycle, _ = _cycle(gs, ledger=ledger)
    cycle.diagnose_gaps = DiagnoseGaps(DiagnoseStore(open_gaps), FakeSearch(answers),
                                       lambda: [])
    cycle.grow_books = GrowBooks(world.gaps, world.books, world.choose_book, world.launch,
                                 world.check_gap, world.citations, world.invent, ledger,
                                 lambda: NOW.date())
    cycle.judge_factory = lambda s: FakeJudge()
    cycle.librarian_factory = lambda s: world.librarian

    result = cycle(cycle_id="j9")

    assert result["diagnose"]["diagnosed"] == 2 and result["diagnose"]["reserved"] is True
    assert "budget_exhausted" not in result["grow"] and "note" not in result
    # The user gap got its terms and its choice between two candidates.
    assert [(c[0], c[1], c[2]) for c in world.launch.calls] == [(11, "user", 9)]
    assert ledger.calls == {"judge": 2, "librarian": 2}


def test_a_queued_growth_mind_is_not_enqueued_twice():
    cycle, _ = _cycle(queued_mind=True)
    result = cycle(cycle_id="j9")
    assert cycle.jobs.queries == [(1, JobState.QUEUED, JobKind.GAP_ANALYSIS),
                                  (1, JobState.QUEUED, JobKind.GROWTH_MIND)]
    assert cycle.jobs.enqueued == _followers()[:1]
    assert "mind_job_id" not in result


def test_an_unavailable_judge_fails_the_cycle_without_enqueuing_the_mind():
    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress, judge_error=AnnotatorUnavailable("quota"))
    with pytest.raises(AnnotatorUnavailable):
        cycle(cycle_id="j9")
    # The stage it failed in is closed; nothing after it runs.
    assert progress.calls[-2:] == [("begin_stage", "2/7 judge sample"), ("end_stage",)]
    assert cycle.group_gaps.calls == [] and cycle.close_and_propose.calls == []
    assert cycle.diagnose_gaps.calls == [] and cycle.grow_books.calls == []
    assert cycle.jobs.enqueued == [] and cycle.jobs.queries == []


def test_the_growth_cycle_handler_runs_the_cycle_with_the_jobs_reporter():
    from types import SimpleNamespace

    from domain.jobs.job import Job
    from presentation.api.handlers import build_handlers

    progress = RecordingProgress()
    cycle, _ = _cycle()
    handler = build_handlers(SimpleNamespace(run_growth_cycle=cycle))[JobKind.GROWTH_CYCLE]
    result = handler(Job(id="j", kind=JobKind.GROWTH_CYCLE, state="running"), progress)
    assert result["gaps"] == {"assigned": 0, "created": 1}
    assert progress.calls[0] == ("plan", STAGES)
    assert cycle.progress is not progress          # the container's instance is untouched


def test_the_backlog_is_read_while_it_was_never_imported():
    reads = []
    cycle, _ = _cycle(reads=reads)
    cycle()
    assert reads == [1]
    assert [c[:2] for c in cycle.import_backlog.calls] == [(["u"], ["b"])]


def test_an_imported_backlog_is_never_read_again():
    progress, reads = RecordingProgress(), []
    cycle, _ = _cycle(progress=progress, imported=True, reads=reads)
    result = cycle()
    assert reads == [] and cycle.import_backlog.calls == []
    assert result["backlog"] == {"imported": 0, "skipped": 0, "already_imported": True}
    assert progress.calls[1:3] == [("begin_stage", "1/7 import backlog"), ("end_stage",)]
    assert len(cycle.judge_sample.calls) == 1 and len(cycle.group_gaps.calls) == 1


def test_each_stage_writes_its_diary_under_the_cycle_id():
    progress = RecordingProgress()
    events = FakeEvents(log=progress.calls)
    cycle, _ = _cycle(progress=progress, events=events,
                      group={"assigned": 0, "created": 1, "opened": [4], "reopened": []})
    cycle(cycle_id="j9")
    assert events.saved == [("j9", [GrowthEvent("gap_opened", gap_id=4)])]
    # Written right after stage 3, before stage 4 began.
    at = progress.calls.index(("diary", "j9"))
    assert progress.calls[at - 2:at + 2] == [
        ("begin_stage", "3/7 group gaps"), ("end_stage",), ("diary", "j9"),
        ("begin_stage", "4/7 diagnose")]


def test_the_tune_and_the_close_write_their_diaries_too():
    events = FakeEvents()
    close = FakeClose(out={**CLOSED, "closed": [5]})
    cycle, _ = _cycle(events=events, close=close,
                      tune={"ran": True, "stuck": [6], "closed": [], "tune": ACCEPTED})
    cycle(cycle_id="j9")
    kinds = [(cid, [(e.kind, e.gap_id) for e in batch]) for cid, batch in events.saved]
    assert kinds == [("j9", [("tune_accepted", None), ("gap_stuck", 6)]),
                     ("j9", [("gap_closed", 5)])]
    assert events.saved[1][1][0].data == {"by": "rerun"}
    # The close got the tune's own result, not the stage's.
    assert cycle.close_and_propose.calls[0][3] == ACCEPTED


def test_an_exhausted_budget_still_runs_close_and_propose():
    events = FakeEvents()
    cycle, _ = _cycle(judge_exhausted=True, events=events)
    result = cycle(cycle_id="j9")
    # Stages 3-5 skipped; the tune and the close still run.
    assert cycle.group_gaps.calls == [] and cycle.grow_books.calls == []
    assert len(cycle.tune_gaps.calls) == 1 and len(cycle.close_and_propose.calls) == 1
    assert result["close"] == CLOSED
    assert result["note"] == "budget exhausted"
    assert ("j9", [GrowthEvent("budget_exhausted", data={"stage": "judge"})]) in events.saved
    assert cycle.jobs.enqueued == _followers()


def test_an_exhausted_close_and_propose_notes_it_once():
    exhausted = FakeClose(out={**CLOSED, "budget_exhausted": True})
    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress, close=exhausted)
    result = cycle(cycle_id="j9")
    assert result["note"] == "budget exhausted" and progress.notes == ["budget exhausted"]

    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress, judge_exhausted=True,
                      close=FakeClose(out={**CLOSED, "budget_exhausted": True}))
    cycle(cycle_id="j9")
    assert progress.notes == ["budget exhausted"]


def test_close_and_propose_without_a_tune_gets_none():
    cycle, _ = _cycle(tune={"ran": False, "reason": "no gap to tune"})
    cycle(cycle_id="j9")
    [(_judge, _writer, _budget, tune, _progress)] = cycle.close_and_propose.calls
    assert tune is None


def test_a_failing_diary_never_fails_the_cycle():
    events = FakeEvents(error=RuntimeError("postgres went away"))
    cycle, _ = _cycle(events=events,
                      group={"assigned": 0, "created": 1, "opened": [4], "reopened": []})
    result = cycle(cycle_id="j9")
    assert events.attempts == 1 and events.saved == []
    assert {"backlog", "judge", "gaps", "diagnose", "grow", "tune", "close"} <= result.keys()
    assert result["mind_job_id"] == "mind-1"


def test_a_result_the_diary_cannot_read_never_fails_the_cycle():
    # A diagnosis entry that is not a (gap, diagnosis) pair: the translator
    # raises on it, and the cycle goes on.
    events = FakeEvents()
    cycle, _ = _cycle(events=events, diagnose_extra={"diagnoses": [7]})
    result = cycle(cycle_id="j9")
    assert result["close"] == CLOSED and events.saved == []


def test_quota_in_a_stage_seven_rerun_writes_the_diary_the_budget_and_the_mind_then_fails():
    """V4 for the reruns too: close and propose ends with `unavailable` (the
    rows written, no draft), and the cycle takes the drafts' path."""
    close = FakeClose(out={**CLOSED, "rechecked": 1, "closed": [4], "unavailable": "quota"})
    events = FakeEvents()
    cycle, _ = _cycle(events=events, close=close,
                      group={"assigned": 0, "created": 1, "opened": [4], "reopened": []},
                      tune={"ran": True, "stuck": [6], "closed": []})
    with pytest.raises(AnnotatorUnavailable, match="quota") as raised:
        cycle(cycle_id="j9")
    assert events.saved == [("j9", [GrowthEvent("gap_opened", gap_id=4)]),
                            ("j9", [GrowthEvent("gap_stuck", gap_id=6, data={"by": "tune"})]),
                            ("j9", [GrowthEvent("gap_closed", gap_id=4, data={"by": "rerun"})])]
    assert cycle.jobs.enqueued == _followers()
    assert raised.value.partial["budget"] == {"limit": GrowthSettings().max_llm_calls, "used": 0}
    assert raised.value.partial["mind_job_id"] == "mind-1"


def test_a_stage_stopped_by_quota_writes_the_diary_of_what_it_did():
    """The partial result on the exception is the stage's diary; the job
    fails without the mind, as before."""
    quota = AnnotatorUnavailable("quota", partial={"diagnoses": [[4, "missing"]]})
    events = FakeEvents()
    cycle, _ = _cycle(events=events)
    cycle.diagnose_gaps = FakeDiagnose(error=quota)
    with pytest.raises(AnnotatorUnavailable, match="quota"):
        cycle(cycle_id="j9")
    assert events.saved == [("j9", [GrowthEvent("gap_diagnosed", gap_id=4,
                                                data={"diagnosis": "missing"})])]
    assert cycle.jobs.enqueued == []


def test_a_stage_stopped_by_a_cancellation_writes_the_diary_of_what_it_did():
    cancelled = JobCancelled("stop")
    cancelled.partial = {"assigned": 0, "created": 1, "opened": [5], "reopened": []}
    events = FakeEvents()
    cycle, _ = _cycle(events=events)
    cycle.group_gaps = FakeGroup(error=cancelled)
    with pytest.raises(JobCancelled):
        cycle(cycle_id="j9")
    assert events.saved == [("j9", [GrowthEvent("gap_opened", gap_id=5)])]


def test_a_stage_stopped_without_a_partial_writes_no_diary():
    events = FakeEvents()
    cycle, _ = _cycle(events=events)
    cycle.diagnose_gaps = FakeDiagnose(error=AnnotatorUnavailable("quota"))
    with pytest.raises(AnnotatorUnavailable):
        cycle(cycle_id="j9")
    assert events.attempts == 0


def test_quota_in_the_drafts_writes_the_close_diary_and_the_mind_then_fails_the_job():
    written = {"id": 9, "gap_id": 6, "book_id": None, "kind": "retrieval", "drafted": False}
    close = FakeClose(out={**CLOSED, "unavailable": "usage limit",
                           "improvements": {"written": [written], "drafted": [], "failed": 0}})
    events = FakeEvents()
    cycle, _ = _cycle(events=events, close=close)
    with pytest.raises(AnnotatorUnavailable, match="usage limit"):
        cycle(cycle_id="j9")
    assert events.saved[-1] == ("j9", [GrowthEvent(
        "improvement_written", gap_id=6,
        data={"improvement_id": 9, "kind": "retrieval", "drafted": False})])
    # The mind is still queued, for the books the day brought in.
    assert cycle.jobs.enqueued == _followers()


def test_a_stage_stopped_by_spent_quota_still_queues_the_analysis_and_the_mind():
    """A quota stop is waiting, not a failure: the cycle's result so far is
    the partial, with the budget and the note, and the day's followers queue."""
    quota = QuotaExhausted("quota exhausted during judge", partial={"diagnoses": [[4, "missing"]]},
                           role="judge")
    events = FakeEvents()
    cycle, _ = _cycle(events=events)
    cycle.diagnose_gaps = FakeDiagnose(error=quota)
    with pytest.raises(QuotaExhausted) as raised:
        cycle(cycle_id="j9")
    assert cycle.jobs.enqueued == _followers()
    partial = raised.value.partial
    assert partial["note"] == "quota exhausted"
    assert partial["diagnose"] == {"diagnoses": [[4, "missing"]]}
    assert partial["mind_job_id"] == "mind-1" and partial["analysis_job_id"] == "analysis-1"
    assert "budget" in partial and "cycle" in partial


def test_a_failing_enqueue_does_not_mask_the_quota_stop():
    quota = QuotaExhausted("quota exhausted during judge", partial={"diagnoses": [[4, "missing"]]},
                           role="judge")
    cycle, _ = _cycle()
    cycle.diagnose_gaps = FakeDiagnose(error=quota)

    def boom(*_a, **_k):
        raise RuntimeError("db down")
    cycle.jobs.enqueue = boom
    with pytest.raises(QuotaExhausted) as raised:
        cycle(cycle_id="j9")
    assert raised.value is quota and quota.partial["note"] == "quota exhausted"


def test_quota_in_the_close_stage_raises_quota_exhausted_with_the_cycle_as_partial():
    close = FakeClose(out={**CLOSED, "unavailable": "usage limit", "quota": True})
    cycle, _ = _cycle(close=close)
    with pytest.raises(QuotaExhausted, match="usage limit") as raised:
        cycle(cycle_id="j9")
    assert cycle.jobs.enqueued == _followers()
    partial = raised.value.partial
    assert partial["note"] == "quota exhausted" and partial["close"]["quota"] is True
    assert partial["mind_job_id"] == "mind-1" and partial["analysis_job_id"] == "analysis-1"


def test_quota_in_the_close_stage_keeps_the_moment_it_comes_back():
    close = FakeClose(out={**CLOSED, "unavailable": "usage limit", "quota": True,
                           "quota_resets_at": "2026-12-11T03:00:00Z"})
    cycle, _ = _cycle(close=close)
    with pytest.raises(QuotaExhausted) as raised:
        cycle(cycle_id="j9")
    assert raised.value.resets_at == "2026-12-11T03:00:00Z"


def test_a_budget_that_cannot_be_read_never_replaces_the_stages_exception():
    class BrokenLedger(FakeLedger):
        def llm_used(self, cycle_id):
            raise RuntimeError("postgres went away")

    quota = QuotaExhausted("quota exhausted during judge", role="judge")
    cycle, _ = _cycle(ledger=BrokenLedger())
    cycle.diagnose_gaps = FakeDiagnose(error=quota)
    with pytest.raises(QuotaExhausted) as raised:
        cycle(cycle_id="j9")
    assert raised.value is quota
    assert quota.partial["budget"]["used"] == 0


def test_an_unreadable_budget_never_masks_the_stage_seven_quota_stop():
    class BrokenLedger(FakeLedger):
        def llm_used(self, cycle_id):
            raise RuntimeError("postgres went away")

    close = FakeClose(out={**CLOSED, "unavailable": "usage limit", "quota": True})
    cycle, _ = _cycle(close=close, ledger=BrokenLedger())
    with pytest.raises(QuotaExhausted, match="usage limit") as raised:
        cycle(cycle_id="j9")
    assert raised.value.partial["budget"]["used"] == 0
