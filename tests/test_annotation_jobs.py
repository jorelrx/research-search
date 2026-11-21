"""The `annotate` and `annotate_backfill` handlers, with a fake container."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from domain.jobs.job import Job, JobKind
from presentation.api.handlers import build_handlers
from shared.exceptions import AnnotatorUnavailable


class SpyProgress:
    job_id = "j1"

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name, *args))
        return record


class FakeAnnotator:
    def __init__(self, fail: dict | None = None) -> None:
        self.fail = fail or {}
        self.calls: list[int] = []
        self.forces: list[bool] = []
        self.paths: list = []
        self.progress = None

    def __call__(self, book_id, force=False, paths=None):
        self.calls.append(book_id)
        self.forces.append(force)
        self.paths.append(paths)
        if book_id in self.fail:
            raise self.fail[book_id]
        return {"book_id": book_id, "annotated": 2, "claims": 3, "concepts": 4}


def _container(annotator, ids=(1, 2, 3)):
    return SimpleNamespace(annotate_book=annotator,
                           annotate_book_inline=annotator,
                           book_ids=lambda: list(ids))


def _job(kind, book_id=None, params=None):
    return Job(id="j1", kind=kind, state="running", book_id=book_id,
               params=params or {})


def test_annotate_job_runs_the_use_case_for_one_book() -> None:
    annotator = FakeAnnotator()
    handlers = build_handlers(_container(annotator))
    result = handlers[JobKind.ANNOTATE](
        _job(JobKind.ANNOTATE, 2, {"force": True}), SpyProgress())
    assert annotator.calls == [2]
    assert annotator.forces == [True]
    assert result["book_id"] == 2
    assert annotator.paths == [None]


def test_annotate_job_passes_the_paths_through() -> None:
    annotator = FakeAnnotator()
    handlers = build_handlers(_container(annotator))
    handlers[JobKind.ANNOTATE](
        _job(JobKind.ANNOTATE, 2, {"force": False, "paths": ["1.f1", "2.f3"]}),
        SpyProgress())
    assert annotator.calls == [2]
    assert annotator.paths == [["1.f1", "2.f3"]]


def test_backfill_stops_on_unavailable_and_resumes() -> None:
    first = FakeAnnotator({2: AnnotatorUnavailable("quota exhausted")})
    handlers = build_handlers(_container(first))
    with pytest.raises(AnnotatorUnavailable, match="quota exhausted"):
        handlers[JobKind.ANNOTATE_BACKFILL](
            _job(JobKind.ANNOTATE_BACKFILL), SpyProgress())
    assert first.calls == [1, 2]          # book 1 done, book 3 never tried

    second = FakeAnnotator()
    handlers = build_handlers(_container(second))
    result = handlers[JobKind.ANNOTATE_BACKFILL](
        _job(JobKind.ANNOTATE_BACKFILL), SpyProgress())
    assert second.calls == [1, 2, 3]
    assert result == {"books": 3, "annotated": 6, "claims": 9, "concepts": 12}


def test_backfill_records_other_failures_and_continues() -> None:
    annotator = FakeAnnotator({2: RuntimeError("db hiccup")})
    handlers = build_handlers(_container(annotator))
    result = handlers[JobKind.ANNOTATE_BACKFILL](
        _job(JobKind.ANNOTATE_BACKFILL), SpyProgress())
    assert annotator.calls == [1, 2, 3]
    assert result["failed"] == {2: "db hiccup"}
    assert result["books"] == 3 and result["annotated"] == 4


def test_backfill_cancellation_propagates_and_is_not_a_failure() -> None:
    from shared.exceptions import JobCancelled
    annotator = FakeAnnotator({2: JobCancelled("cancelled")})
    handlers = build_handlers(_container(annotator))
    with pytest.raises(JobCancelled):
        handlers[JobKind.ANNOTATE_BACKFILL](
            _job(JobKind.ANNOTATE_BACKFILL), SpyProgress())
    assert annotator.calls == [1, 2]


def test_with_progress_rebinds_the_ingest_annotator() -> None:
    from dataclasses import dataclass, field

    from presentation.api.handlers import _with_progress

    @dataclass
    class Inner:
        progress: object = None

    @dataclass
    class Ingest:
        annotate_book: Inner = field(default_factory=Inner)
        progress: object = None

    original = Ingest()
    marker = object()
    clone = _with_progress(original, marker)
    assert clone.annotate_book.progress is marker
    assert original.annotate_book.progress is None


def test_bad_provider_does_not_break_wiring_and_fails_on_first_annotate(
        monkeypatch) -> None:
    from infrastructure.annotation.llm_annotator import LLMAnnotator
    from infrastructure.config import settings as settings_module
    from infrastructure.llm.factory import chat_model

    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "bogus")
    s = settings_module.Settings()
    annotator = LLMAnnotator(factory=lambda: chat_model(s),
                             provider=s.llm_provider, model=s.llm_resolved_model)
    assert annotator.provider == "bogus"
    with pytest.raises(AnnotatorUnavailable, match="RESEARCH_LLM_PROVIDER"):
        annotator.annotate([])


class OutcomeAnnotator(FakeAnnotator):
    """Returns a scripted outcome per book instead of a fixed success."""

    def __init__(self, outcomes: dict) -> None:
        super().__init__()
        self.outcomes = outcomes

    def __call__(self, book_id, force=False):
        self.calls.append(book_id)
        return {"book_id": book_id, "annotated": 0, "failed": 0, "claims": 0,
                "concepts": 0, **self.outcomes.get(book_id, {"annotated": 1})}


_ALL_FAILED = {"annotated": 0, "failed": 4}


def test_backfill_stops_after_three_books_in_a_row_with_every_fragment_failed() -> None:
    annotator = OutcomeAnnotator({2: _ALL_FAILED, 3: _ALL_FAILED, 4: _ALL_FAILED})
    handlers = build_handlers(_container(annotator, ids=(1, 2, 3, 4, 5)))
    with pytest.raises(AnnotatorUnavailable, match="3 books in a row"):
        handlers[JobKind.ANNOTATE_BACKFILL](
            _job(JobKind.ANNOTATE_BACKFILL), SpyProgress())
    assert annotator.calls == [1, 2, 3, 4]           # book 5 never paid for


def test_backfill_streak_resets_on_an_annotated_book_and_ignores_skipped_ones() -> None:
    annotator = OutcomeAnnotator({
        1: _ALL_FAILED, 2: _ALL_FAILED, 3: {"annotated": 1, "failed": 3},
        4: _ALL_FAILED, 5: {"annotated": 0, "failed": 0}, 6: _ALL_FAILED})
    handlers = build_handlers(_container(annotator, ids=(1, 2, 3, 4, 5, 6)))
    result = handlers[JobKind.ANNOTATE_BACKFILL](
        _job(JobKind.ANNOTATE_BACKFILL), SpyProgress())
    assert annotator.calls == [1, 2, 3, 4, 5, 6]
    assert result["books"] == 6
