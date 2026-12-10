"""The growth handlers: the cycle gets its job id, the followup its params,
and `growth_mind` owns the job's panel while the use cases inside stay hidden.
The followup and the mind write their diaries under the cycle that queued them."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from application.growth.diary import GrowthDiary
from application.growth.grow_mind import STAGES as MIND_STAGES
from domain.growth.diary import GrowthEvent
from domain.jobs.job import Job, JobKind, JobState
from presentation.api import handlers
from presentation.api.handlers import build_handlers
from shared.exceptions import AnnotatorUnavailable, JobCancelled


class Recorder:
    """A use case double: records its calls and the reporter it ran with."""

    def __init__(self, result=None, plan=None) -> None:
        self.calls: list[tuple] = []
        self.reporters: list = []
        self.progress = None
        self.result = result if result is not None else {}
        self.plan = plan
        self.error: Exception | None = None

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        self.reporters.append(self.progress)
        if self.error is not None:
            raise self.error
        if self.plan:
            # A use case that owns stages of its own announces them.
            self.progress.plan(self.plan)
            self.progress.begin_stage(self.plan[0])
            self.progress.end_stage()
        return self.result


class FakeGrowthBooks:
    def __init__(self, pending) -> None:
        self.pending = list(pending)
        self.phases: list[tuple] = []

    def mind_pending(self):
        return list(self.pending)

    def set_mind_phase(self, book_id, phase):
        self.phases.append((book_id, phase))


class FakeEvents:
    def __init__(self) -> None:
        self.saved: list[tuple] = []

    def add(self, cycle_id, events):
        self.saved.append((cycle_id, list(events)))
        return len(events)


class Container:
    def __init__(self) -> None:
        self.events = FakeEvents()
        self.growth_diary = GrowthDiary(self.events)
        self.run_growth_cycle = Recorder(result={"cycle": 1})
        self.growth_followup = Recorder(result={"attempt": 3})
        self.growth_books = FakeGrowthBooks([(11, "pending")])
        self.annotate_book_inline = Recorder({"failed": 0}, plan=["1/1 annotate"])
        self.resolve_concepts = Recorder(
            {"merged_vector": 1}, plan=["1/2 label vectors", "2/2 resolve pairs"])
        self.relate_book_inline = Recorder({"failed": 0}, plan=["1/1 relate"])
        self.project_mind_inline = Recorder({"Claim": 3}, plan=["1/1 project"])
        self.tune_search_job = Recorder({"ran": True})
        self.book_ids = lambda: [11]
        self.mind_max_minutes = 240
        self.growth_settings = SimpleNamespace(
            get=lambda: SimpleNamespace(mind_max_minutes=self.mind_max_minutes))


class Progress:
    job_id = "j1"

    def __init__(self) -> None:
        self.stages: list[str] = []
        self.begun: list[str] = []

    def plan(self, labels): self.stages = list(labels)
    def note(self, text): pass
    def begin_stage(self, label, total=None): self.begun.append(label)
    def set_total(self, total): pass
    def advance(self, amount=1): pass
    def detail(self, text): pass
    def end_stage(self, summary=""): pass


def _job(kind: str, params: dict | None = None, book_id: int | None = None) -> Job:
    return Job(id="j1", kind=kind, state=JobState.RUNNING, book_id=book_id,
               params=params or {})


def test_the_cycle_handler_passes_its_job_id():
    container, progress = Container(), Progress()
    result = build_handlers(container)[JobKind.GROWTH_CYCLE](
        _job(JobKind.GROWTH_CYCLE), progress)
    assert result == {"cycle": 1}
    assert container.run_growth_cycle.calls == [((), {"cycle_id": "j1"})]
    assert container.run_growth_cycle.reporters == [progress]
    assert container.run_growth_cycle.progress is None     # the container's instance


def test_the_tune_handler_passes_its_job_id():
    container, progress = Container(), Progress()
    job = Job(id="j5", kind=JobKind.TUNE_SEARCH, state=JobState.RUNNING,
              params={"manual": True})
    result = build_handlers(container)[JobKind.TUNE_SEARCH](job, progress)
    assert result == {"ran": True}
    assert container.tune_search_job.calls == [(("j5",), {})]
    assert container.tune_search_job.reporters == [progress]
    assert container.tune_search_job.progress is None      # the container's instance


def test_the_followup_handler_passes_the_job_params():
    container, progress = Container(), Progress()
    params = {"ingest_job_id": "ing", "attempt_id": 3, "cycle_id": "c", "waits": 0,
              "chain": 0}
    result = build_handlers(container)[JobKind.GROWTH_FOLLOWUP](
        _job(JobKind.GROWTH_FOLLOWUP, params, book_id=11), progress)
    assert result == {"attempt": 3}
    assert container.growth_followup.calls == [((params,), {})]
    assert container.growth_followup.reporters == [progress]
    # Still waiting for its ingest: nothing for the diary.
    assert container.events.saved == []


def test_the_followup_handler_writes_the_followup_diary():
    container, progress = Container(), Progress()
    container.growth_followup.result = {"attempt": 3, "book_id": 11, "gap_id": 4,
                                        "ingest": "completed", "skipped": False,
                                        "check": {"outcome": "closed"}}
    params = {"ingest_job_id": "ing", "attempt_id": 3, "cycle_id": "c7", "waits": 0,
              "chain": 0}
    result = build_handlers(container)[JobKind.GROWTH_FOLLOWUP](
        _job(JobKind.GROWTH_FOLLOWUP, params, book_id=11), progress)
    assert result == container.growth_followup.result
    # Under the cycle that queued it, not under the followup's own job id.
    assert container.events.saved == [("c7", [
        GrowthEvent("ingest_finished", gap_id=4, book_id=11,
                    data={"attempt_id": 3, "state": "completed", "skipped": False}),
        GrowthEvent("gap_closed", gap_id=4, book_id=11, data={"by": "book", "attempt_id": 3}),
    ])]


@pytest.mark.parametrize("error", [AnnotatorUnavailable("usage limit"), JobCancelled("stop")])
def test_a_followup_stopped_in_its_check_still_writes_ingest_finished(error):
    """Quota (or a cancellation) in the gap check: the attempt already
    completed, so its `ingest_finished` goes in the diary from the partial."""
    container, progress = Container(), Progress()
    error.partial = {"attempt": 3, "book_id": 11, "gap_id": 4, "ingest": "completed",
                     "skipped": False}
    container.growth_followup.error = error
    params = {"ingest_job_id": "ing", "attempt_id": 3, "cycle_id": "c7", "waits": 0,
              "chain": 0}
    with pytest.raises(type(error)):
        build_handlers(container)[JobKind.GROWTH_FOLLOWUP](
            _job(JobKind.GROWTH_FOLLOWUP, params, book_id=11), progress)
    assert container.events.saved == [("c7", [
        GrowthEvent("ingest_finished", gap_id=4, book_id=11,
                    data={"attempt_id": 3, "state": "completed", "skipped": False})])]


def test_a_followup_stopped_without_a_partial_writes_no_diary():
    container, progress = Container(), Progress()
    container.growth_followup.error = AnnotatorUnavailable("usage limit")
    params = {"ingest_job_id": "ing", "attempt_id": 3, "cycle_id": "c7", "waits": 0,
              "chain": 0}
    with pytest.raises(AnnotatorUnavailable):
        build_handlers(container)[JobKind.GROWTH_FOLLOWUP](
            _job(JobKind.GROWTH_FOLLOWUP, params, book_id=11), progress)
    assert container.events.saved == []


def test_the_mind_handler_writes_the_mind_phases():
    """Only the phases this run moved: 12 was already annotated, so it gets
    `related` and `projected`, never a second `annotated`; 11 is annotated
    after them."""
    container, progress = Container(), Progress()
    container.growth_books = FakeGrowthBooks([(11, "pending"), (12, "annotated")])
    container.book_ids = lambda: [11, 12]
    build_handlers(container)[JobKind.GROWTH_MIND](
        _job(JobKind.GROWTH_MIND, {"cycle_id": "c7"}), progress)
    [(cycle_id, events)] = container.events.saved
    assert cycle_id == "c7"
    assert [(e.book_id, e.data["phase"]) for e in events] == [
        (11, "annotated"), (12, "related"), (12, "projected")]
    assert {e.kind for e in events} == {"mind_phase"}


class FakeClock:
    """A monotonic clock that moves an hour on every reading."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        self.now += 3600.0
        return self.now


def test_the_mind_handler_boxes_the_run_with_mind_max_minutes(monkeypatch):
    """The deadline comes from the settings read at the job's start: with 90
    minutes and a clock that moves an hour per reading, the first book is
    annotated and the second is left for the next run."""
    clock = FakeClock()
    monkeypatch.setattr(handlers, "time", clock)
    container, progress = Container(), Progress()
    container.mind_max_minutes = 90
    container.growth_books = FakeGrowthBooks([(11, "pending"), (12, "pending")])
    container.book_ids = lambda: [11, 12]
    result = build_handlers(container)[JobKind.GROWTH_MIND](
        _job(JobKind.GROWTH_MIND, {"cycle_id": "c7"}), progress)
    assert container.annotate_book_inline.calls == [((11,), {})]
    assert result["time_box"] is True


def test_zero_mind_max_minutes_is_no_limit(monkeypatch):
    monkeypatch.setattr(handlers, "time", FakeClock())
    container, progress = Container(), Progress()
    container.mind_max_minutes = 0
    container.growth_books = FakeGrowthBooks([(11, "pending"), (12, "pending")])
    container.book_ids = lambda: [11, 12]
    result = build_handlers(container)[JobKind.GROWTH_MIND](
        _job(JobKind.GROWTH_MIND, {"cycle_id": "c7"}), progress)
    assert container.annotate_book_inline.calls == [((11,), {}), ((12,), {})]
    assert "time_box" not in result


class StopsAt:
    """An annotator that raises on one book, after annotating the others."""

    def __init__(self, book_id: int, error: Exception) -> None:
        self.book_id, self.error, self.progress = book_id, error, None

    def __call__(self, book_id):
        if book_id == self.book_id:
            raise self.error
        return {"failed": 0}


@pytest.mark.parametrize("error", [AnnotatorUnavailable("usage limit"), JobCancelled("stop")])
def test_a_stopped_mind_run_still_writes_the_phases_it_moved(error):
    container, progress = Container(), Progress()
    container.growth_books = FakeGrowthBooks([(11, "pending"), (12, "pending")])
    container.book_ids = lambda: [11, 12]
    container.annotate_book_inline = StopsAt(12, error)
    with pytest.raises(type(error)):
        build_handlers(container)[JobKind.GROWTH_MIND](
            _job(JobKind.GROWTH_MIND, {"cycle_id": "c7"}), progress)
    assert container.growth_books.phases == [(11, "annotated")]
    assert container.events.saved == [
        ("c7", [GrowthEvent("mind_phase", book_id=11, data={"phase": "annotated"})])]


def test_a_mind_run_that_moved_nothing_writes_no_diary():
    container, progress = Container(), Progress()
    container.growth_books = FakeGrowthBooks([])
    build_handlers(container)[JobKind.GROWTH_MIND](_job(JobKind.GROWTH_MIND), progress)
    assert container.events.saved == []


def test_the_mind_handler_hides_the_inner_stages():
    container, progress = Container(), Progress()
    container.growth_books = FakeGrowthBooks([(11, "annotated"), (12, "pending")])
    container.book_ids = lambda: [11, 12]
    result = build_handlers(container)[JobKind.GROWTH_MIND](_job(JobKind.GROWTH_MIND),
                                                            progress)
    # The resolver (and the others) planned stages of their own: none reached the job.
    assert progress.stages == list(MIND_STAGES)
    assert progress.begun == list(MIND_STAGES)
    assert container.annotate_book_inline.calls == [((12,), {})]
    assert container.resolve_concepts.calls == [((), {})]
    assert container.relate_book_inline.calls == [((11,), {})]
    assert container.project_mind_inline.calls == [((), {})]
    for use_case in (container.annotate_book_inline, container.resolve_concepts,
                     container.relate_book_inline, container.project_mind_inline):
        (reporter,) = use_case.reporters
        assert reporter is not progress and reporter is not None
    assert container.growth_books.phases == [
        (11, "related"), (11, "projected"), (12, "annotated")]
    assert result["projected"] == [11]


def test_the_gap_analysis_handler_runs_with_its_own_budget_and_the_judge():
    container, progress = Container(), Progress()
    container.analyse_gaps = Recorder({"analysed": [7]})
    container.growth_ledger = object()
    container.judge_factory = lambda gs: ("judge", gs.judge_provider)
    container.growth_settings = SimpleNamespace(get=lambda: SimpleNamespace(
        analysis_llm_calls=9, diagnose_questions=2, judge_provider="codex"))
    job = Job(id="j9", kind=JobKind.GAP_ANALYSIS, state=JobState.RUNNING, params={})
    result = build_handlers(container)[JobKind.GAP_ANALYSIS](job, progress)
    assert result == {"analysed": [7]}
    ((judge, budget), kwargs), = container.analyse_gaps.calls
    assert judge == ("judge", "codex") and kwargs == {"max_questions": 2, "job_id": "j9"}
    assert (budget.ledger, budget.cycle_id, budget.limit) == (container.growth_ledger, "j9", 9)
    assert container.analyse_gaps.reporters == [progress]
    assert container.analyse_gaps.progress is None         # the container's instance
