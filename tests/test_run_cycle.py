"""`RunGrowthCycle`: six stages in order, one LLM budget per cycle, the mind last."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pytest

from application.growth.run_cycle import STAGES, RunGrowthCycle
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind, JobState
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable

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

    def __call__(self, min_score):
        self.calls.append((min_score, self.progress))
        return {"assigned": 0, "created": 1}


@dataclass
class FakeDiagnose:
    calls: list = field(default_factory=list)
    progress: object = None
    exhausted: bool = False
    reserved: bool = False

    def __call__(self, judge, budget, max_questions):
        self.calls.append((judge, budget, max_questions, self.progress))
        out = {"diagnosed": 1, "missing": 1, "misranked": 0, "failed": 0}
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


@dataclass
class FakeTuneGaps:
    calls: list = field(default_factory=list)
    progress: object = None

    def __call__(self, gs, judge, budget, run_id):
        self.calls.append((gs, judge, budget, run_id, self.progress))
        return {"ran": True, "stuck": [], "closed": []}


class FakeLedger:
    def __init__(self, cycles=6, used=None):
        self.cycles = cycles
        self.used = used or {}

    def next_cycle(self):
        self.cycles += 1
        return self.cycles

    def llm_used(self, cycle_id):
        return self.used.get(cycle_id, 0)


class FakeJobs:
    def __init__(self, queued_mind=False):
        self.enqueued: list[tuple] = []
        self.queries: list[tuple] = []
        self.queued_mind = queued_mind

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        self.queries.append((limit, state, kind))
        return ["queued-mind"] if self.queued_mind else []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "mind-1"


class FakeStore:
    def __init__(self, gs: GrowthSettings):
        self.gs = gs
        self.reads = 0

    def get(self):
        self.reads += 1
        return self.gs


def _cycle(gs=None, progress=None, judge_error=None, imported=False, reads=None,
           judge_exhausted=False, diagnose_exhausted=False, queued_mind=False,
           ledger=None, diagnose_reserved=False, grow_exhausted=False):
    built = []
    reads = [] if reads is None else reads
    cycle = RunGrowthCycle(
        import_backlog=FakeImport(done=imported),
        judge_sample=FakeJudgeSample(error=judge_error, exhausted=judge_exhausted),
        group_gaps=FakeGroup(), settings=FakeStore(gs or GrowthSettings()),
        judge_factory=lambda s: built.append(s) or "judge",
        read_backlog=lambda: reads.append(1) or (["u"], ["b"]), now=lambda: NOW,
        diagnose_gaps=FakeDiagnose(exhausted=diagnose_exhausted, reserved=diagnose_reserved),
        grow_books=FakeGrow(exhausted=grow_exhausted),
        ledger=ledger or FakeLedger(),
        librarian_factory=lambda s: ("librarian", s),
        inventor_factory=lambda s: ("inventor", s),
        jobs=FakeJobs(queued_mind),
        tune_gaps=FakeTuneGaps(),
        progress=progress or NullProgress())
    return cycle, built


def test_the_cycle_runs_six_stages_in_order():
    progress = RecordingProgress()
    gs = GrowthSettings()
    cycle, _ = _cycle(gs, progress=progress, ledger=FakeLedger(used={"j9": 4}))
    result = cycle(cycle_id="j9")
    assert STAGES[3] == "4/6 diagnose" and STAGES[5] == "6/6 tune"
    assert progress.calls == [
        ("plan", STAGES),
        ("begin_stage", "1/6 import backlog"), ("end_stage",),
        ("begin_stage", "2/6 judge sample"), ("end_stage",),
        ("begin_stage", "3/6 group gaps"), ("end_stage",),
        ("begin_stage", "4/6 diagnose"), ("end_stage",),
        ("begin_stage", "5/6 grow"), ("end_stage",),
        ("begin_stage", "6/6 tune"), ("end_stage",),
    ]
    (got_gs, judge, budget, run_id, reporter), = cycle.tune_gaps.calls
    assert (got_gs, judge, run_id, reporter) == (gs, "judge", "j9", progress)
    # The cycle's one budget, keyed by its job.
    assert budget is cycle.grow_books.calls[0][4] and budget.cycle_id == "j9"
    assert cycle.tune_gaps.progress is None          # the container's instance
    assert result == {
        "cycle": 7,
        "backlog": {"imported": 1, "skipped": 0, "failed": 0},
        "judge": {"judged": 20}, "gaps": {"assigned": 0, "created": 1},
        "diagnose": {"diagnosed": 1, "missing": 1, "misranked": 0, "failed": 0},
        "grow": {"launched": [11]},
        "tune": {"ran": True, "stuck": [], "closed": []},
        "budget": {"limit": 80, "used": 4},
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
    assert result["tune"] == {"ran": True, "stuck": [], "closed": []}
    assert progress.calls[-4:] == [("begin_stage", "2/6 judge sample"), ("end_stage",),
                                   ("begin_stage", "6/6 tune"), ("end_stage",)]
    assert cycle.jobs.enqueued == [(JobKind.GROWTH_MIND, None, {"cycle_id": "j9"})]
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
    assert cycle.jobs.enqueued == [(JobKind.GROWTH_MIND, None, {"cycle_id": "j9"})]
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
    assert cycle.jobs.queries == [(1, JobState.QUEUED, JobKind.GROWTH_MIND)]
    assert cycle.jobs.enqueued == []
    assert "mind_job_id" not in result


def test_an_unavailable_judge_fails_the_cycle_without_enqueuing_the_mind():
    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress, judge_error=AnnotatorUnavailable("quota"))
    with pytest.raises(AnnotatorUnavailable):
        cycle(cycle_id="j9")
    # The stage it failed in is closed; nothing after it runs.
    assert progress.calls[-2:] == [("begin_stage", "2/6 judge sample"), ("end_stage",)]
    assert cycle.group_gaps.calls == []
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
    assert progress.calls[1:3] == [("begin_stage", "1/6 import backlog"), ("end_stage",)]
    assert len(cycle.judge_sample.calls) == 1 and len(cycle.group_gaps.calls) == 1
