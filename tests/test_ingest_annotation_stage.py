"""Stage 7 of the ingestion: the annotation. Like the graph it runs after the
book is `completed`, and its failure never undoes the book."""
from __future__ import annotations

import pytest

from application.ingestion.ingest_book import _STAGE_LABELS
from shared.exceptions import AnnotatorUnavailable, JobCancelled
from tests.test_progress import SpyProgress, _fragment, _ingest_book


class MarkingState:
    def __init__(self, events: list) -> None:
        self.events = events

    def mark_stage(self, book_id, stage, status, error=None) -> None:
        self.events.append(("mark", stage, status))


def _build(annotate, progress=None, events=None):
    events = events if events is not None else []
    ingest = _ingest_book(progress or SpyProgress(), [_fragment(1), _fragment(2)])
    ingest.annotate_book = annotate
    ingest.state = MarkingState(events)
    return ingest


def test_stage_seven_runs_after_completed() -> None:
    events: list = []
    progress = SpyProgress()

    def annotate(book_id):
        events.append(("annotate", book_id))
        return {"annotated": 3}

    result = _build(annotate, progress, events)(book_id=1342)

    labels = [c[1] for c in progress.calls if c[0] == "begin_stage"]
    assert labels == list(_STAGE_LABELS)
    assert labels[0].startswith("1/7") and labels[-1] == "7/7 annotate"
    assert progress.names().count("end_stage") == 7
    assert events.index(("mark", "completed", "ok")) < events.index(("annotate", 1342))
    assert result["annotation"] == {"annotated": 3}


def test_stage_seven_failure_is_not_fatal() -> None:
    progress = SpyProgress()

    def boom(book_id):
        raise AnnotatorUnavailable("quota")

    result = _build(boom, progress)(book_id=1342)

    assert result["annotation"] == "failed: quota"
    assert progress.names().count("end_stage") == 7


def test_stage_seven_skipped_when_not_wired() -> None:
    progress = SpyProgress()
    result = _build(None, progress)(book_id=1342)
    assert "annotation" not in result
    assert any(c == ("note", "annotation: not configured") for c in progress.calls)


def test_stage_seven_is_deferred_when_annotate_is_false() -> None:
    calls, progress = [], SpyProgress()
    result = _build(lambda b: calls.append(b) or {}, progress)(
        book_id=1342, annotate=False)
    assert calls == [] and result["annotation"] == "deferred"
    assert progress.names().count("end_stage") == 7
    assert ("note", "annotation: deferred to growth_mind") in progress.calls


def test_cancellation_in_stage_seven_propagates() -> None:
    def cancelled(book_id):
        raise JobCancelled("cancelled")

    with pytest.raises(JobCancelled):
        _build(cancelled)(book_id=1342)
