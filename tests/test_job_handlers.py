"""The handlers bind a job to a use case, and a job's reporter to that use
case's progress. Nothing else — the use cases are unchanged."""
from __future__ import annotations

from domain.jobs.job import Job, JobKind, JobState
from presentation.api.handlers import build_handlers


class Recorder:
    def __init__(self, result=None) -> None:
        self.calls: list[tuple] = []
        self.progress = None
        self.result = result if result is not None else {"vectors": 3611}

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result


class FakeContainer:
    def __init__(self) -> None:
        self.ingest_book = Recorder()
        self.reindex_book = Recorder(result=3611)
        self.store_book_vector = Recorder(result=True)
        self.store_book_vector.missing = lambda: [11, 2680]


def _job(kind: str, params: dict | None = None) -> Job:
    return Job(id="j1", kind=kind, state=JobState.RUNNING, book_id=2680,
               params=params or {})


class Progress:
    job_id = "j1"

    def __init__(self) -> None:
        self.stages: list[str] = []

    def plan(self, labels): self.stages = list(labels)
    def note(self, text): pass
    def begin_stage(self, label, total=None): pass
    def set_total(self, total): pass
    def advance(self, amount=1): pass
    def detail(self, text): pass
    def end_stage(self, summary=""): pass


def test_ingest_handler_passes_reingest_through() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    handlers[JobKind.INGEST](_job(JobKind.INGEST, {"reingest": True}), Progress())
    args, kwargs = container.ingest_book.calls[0]
    assert kwargs["reingest"] is True or args[1] is True


def test_ingest_handler_passes_the_explicit_coverage_override():
    container = FakeContainer()
    handlers = build_handlers(container)
    handlers[JobKind.INGEST](
        _job(JobKind.INGEST, {"allow_low_coverage": True}), Progress())
    assert container.ingest_book.calls[0][1] == {
        "reingest": False, "allow_low_coverage": True}


def test_reindex_handler_reports_the_points_written() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    result = handlers[JobKind.REINDEX](_job(JobKind.REINDEX), Progress())
    assert result["vectors"] == 3611


def test_backfill_encodes_only_the_books_without_a_vector() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    result = handlers[JobKind.BACKFILL](_job(JobKind.BACKFILL, {"all": False}),
                                        Progress())
    assert result["books"] == 2


def test_every_kind_has_a_handler() -> None:
    handlers = build_handlers(FakeContainer())
    assert set(handlers) == {JobKind.INGEST, JobKind.REINDEX, JobKind.BACKFILL}
