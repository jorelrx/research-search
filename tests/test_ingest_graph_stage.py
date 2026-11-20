"""Stage 6 of the ingestion: the graph. Derived, so its failure must never
undo a book that is already fully ingested."""
from __future__ import annotations

from application.ingestion.ingest_book import _STAGE_LABELS
from tests.test_progress import SpyProgress, _fragment, _ingest_book


class MarkingState:
    def __init__(self) -> None:
        self.marks: list[tuple] = []

    def mark_stage(self, book_id, stage, status, error=None) -> None:
        self.marks.append((stage, status))


def _build(link, progress=None):
    ingest = _ingest_book(progress or SpyProgress(), [_fragment(1), _fragment(2)])
    ingest.link_echoes = link
    ingest.state = MarkingState()
    return ingest


def test_graph_stage_runs_after_vectors_and_reports_echoes() -> None:
    progress = SpyProgress()
    result = _build(lambda book_id: 7, progress)(book_id=1342)

    assert result["echoes"] == 7
    labels = [c[1] for c in progress.calls if c[0] == "begin_stage"]
    assert labels[-1] == "6/6 graph" == _STAGE_LABELS[-1]
    assert len(labels) == 6
    assert progress.names().count("end_stage") == 6


def test_graph_stage_failure_keeps_the_book_completed() -> None:
    progress = SpyProgress()

    def boom(book_id):
        raise RuntimeError("neo4j down")

    ingest = _build(boom, progress)
    result = ingest(book_id=1342)

    assert result["graph"].startswith("failed:")
    assert ("completed", "ok") in [(s, st) for s, st in ingest.state.marks]
    assert progress.names().count("end_stage") == 6
    assert any(c[0] == "note" and c[1].startswith("graph: failed")
               for c in progress.calls)


def test_without_a_linker_the_stage_is_noted_not_skipped() -> None:
    progress = SpyProgress()
    result = _build(None, progress)(book_id=1342)
    assert "echoes" not in result
    assert any(c == ("note", "graph: not configured") for c in progress.calls)


def test_cancellation_in_the_graph_stage_propagates() -> None:
    import pytest
    from shared.exceptions import JobCancelled

    def cancelled(book_id):
        raise JobCancelled("cancelled")

    with pytest.raises(JobCancelled):
        _build(cancelled)(book_id=1342)
