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
        self.progress = None

    def __call__(self, book_id, force=False):
        self.calls.append(book_id)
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
    assert result["book_id"] == 2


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
