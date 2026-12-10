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


# --- on_completed: the book's mind row (book_mind) -------------------------


def _with_mind(annotate, events=None):
    calls: list[tuple[int, bool]] = []
    ingest = _build(annotate, events=events)
    ingest.on_completed = lambda book_id, clean: calls.append((book_id, clean))
    return ingest, calls


def test_on_completed_resets_the_mind_at_completed_then_says_annotated_when_clean() -> None:
    """`pending` as soon as the book is `completed` (a restart in stages 6-7
    requeues an ingest that skips), `annotated` once stage 7 left nothing failed."""
    events: list = []
    ingest = _build(lambda b: events.append(("annotate", b)) or {"failed": 0}, events=events)
    ingest.on_completed = lambda book_id, clean: events.append(("mind", book_id, clean))
    ingest(book_id=1342)
    minds = [e for e in events if e[0] == "mind"]
    assert minds == [("mind", 1342, False), ("mind", 1342, True)]
    order = events.index
    assert (order(("mark", "completed", "ok")) < order(("mind", 1342, False))
            < order(("annotate", 1342)) < order(("mind", 1342, True)))


@pytest.mark.parametrize("annotate, kwargs", [
    (lambda b: {"annotated": 2, "failed": 1}, {}),        # failed fragments
    (lambda b: {}, {"annotate": False}),                  # deferred to growth_mind
    (None, {}),                                           # stage 7 not wired
])
def test_on_completed_says_pending_unless_the_annotation_was_clean(annotate, kwargs) -> None:
    ingest, calls = _with_mind(annotate)
    ingest(book_id=1342, **kwargs)
    assert calls == [(1342, False)]


def test_on_completed_says_pending_when_stage_seven_raised() -> None:
    def boom(book_id):
        raise AnnotatorUnavailable("quota")

    ingest, calls = _with_mind(boom)
    ingest(book_id=1342)
    assert calls == [(1342, False)]


@pytest.mark.parametrize("stage", ["graph", "annotate"])
def test_a_cancellation_in_stages_six_or_seven_leaves_the_mind_reset(stage) -> None:
    """The book is `completed` and its text written: without the row, a rerun
    (a skip) would never give it one."""
    def cancelled(book_id):
        raise JobCancelled("cancelled")

    ingest, calls = _with_mind(cancelled if stage == "annotate" else (lambda b: {"failed": 0}))
    if stage == "graph":
        ingest.link_echoes = cancelled
    with pytest.raises(JobCancelled):
        ingest(book_id=1342)
    assert calls == [(1342, False)]


def test_a_failing_on_completed_never_fails_the_ingest() -> None:
    ingest = _build(lambda b: {"failed": 0})

    def broken(book_id, clean):
        raise RuntimeError("book_mind missing")

    ingest.on_completed = broken
    result = ingest(book_id=1342)
    assert result["skipped"] is False and result["annotation"] == {"failed": 0}


def test_a_skipped_book_does_not_touch_its_mind() -> None:
    from types import SimpleNamespace

    ingest, calls = _with_mind(lambda b: {"failed": 0})
    ingest.state_reader = SimpleNamespace(state_of=lambda book_id: SimpleNamespace(
        versions_match=lambda c, m: True, completed_with=lambda c, m: True))
    assert ingest(book_id=1342)["skipped"] is True
    assert calls == []
