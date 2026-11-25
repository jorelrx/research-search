"""The `relate` and `relate_backfill` handlers, with a fake container."""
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


class FakeRelate:
    def __init__(self, outcomes: dict | None = None) -> None:
        self.outcomes = outcomes or {}
        self.calls: list[tuple] = []
        self.progress = None

    def __call__(self, book_id, force=False):
        self.calls.append((book_id, force))
        outcome = self.outcomes.get(book_id)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome or {"book_id": book_id, "judged": 2, "relations": 1,
                           "failed": 0}


def _container(relate, ids=(1, 2, 3, 4)):
    return SimpleNamespace(relate_book=relate, relate_book_inline=relate,
                           book_ids=lambda: list(ids))


def _job(kind, book_id=None, params=None):
    return Job(id="j1", kind=kind, state="running", book_id=book_id,
               params=params or {})


def test_relate_job_passes_force() -> None:
    relate = FakeRelate()
    result = build_handlers(_container(relate))[JobKind.RELATE](
        _job(JobKind.RELATE, 2, {"force": True}), SpyProgress())
    assert relate.calls == [(2, True)] and result["book_id"] == 2


def test_backfill_relates_every_book_and_sums() -> None:
    relate = FakeRelate({2: RuntimeError("neo4j hiccup")})
    progress = SpyProgress()
    result = build_handlers(_container(relate))[JobKind.RELATE_BACKFILL](
        _job(JobKind.RELATE_BACKFILL), progress)
    assert [c[0] for c in relate.calls] == [1, 2, 3, 4]
    assert result == {"books": 4, "judged": 6, "relations": 3,
                      "failed": {2: "neo4j hiccup"}}
    assert ("begin_stage", "1/1 relate books") in progress.calls


def test_backfill_stops_on_unavailable() -> None:
    relate = FakeRelate({2: AnnotatorUnavailable("quota")})
    with pytest.raises(AnnotatorUnavailable):
        build_handlers(_container(relate))[JobKind.RELATE_BACKFILL](
            _job(JobKind.RELATE_BACKFILL), SpyProgress())
    assert [c[0] for c in relate.calls] == [1, 2]


def test_backfill_stops_after_three_books_with_everything_failed() -> None:
    dead = {"judged": 0, "relations": 0, "failed": 2}
    idle = {"judged": 0, "relations": 0, "failed": 0}
    relate = FakeRelate({1: dead, 2: idle, 3: dead, 4: dead})
    with pytest.raises(AnnotatorUnavailable):
        build_handlers(_container(relate, ids=(1, 2, 3, 4, 5)))[JobKind.RELATE_BACKFILL](
            _job(JobKind.RELATE_BACKFILL), SpyProgress())
    assert [c[0] for c in relate.calls] == [1, 2, 3, 4]
