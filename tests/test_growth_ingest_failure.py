"""Which ingest failures are the book's own fault (permanent) and which are
transient: only the first may exclude the book for good."""
from __future__ import annotations

import pytest

from domain.growth.books import failed_attempt_state
from domain.ingestion.ingestion_state import IngestionState
from shared.exceptions import InsufficientCoverage
# The real IngestBook over the fakes of its own tests: the messages are the ones it raises.
from test_ingest_resume import BOOK, MODEL, Spy, _use_case


def _error_of(use_case) -> str:
    """The text the worker stores in `job.error`: `str(exc)` of what IngestBook raised."""
    with pytest.raises(Exception) as raised:
        use_case(BOOK)
    return str(raised.value)


def test_a_coverage_refusal_is_permanent() -> None:
    use_case = _use_case(Spy(None, coverage=0.42))
    with pytest.raises(InsufficientCoverage) as raised:
        use_case(BOOK)
    assert failed_attempt_state("failed", str(raised.value)) == "failed"


def test_a_book_without_indexable_fragments_is_permanent() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", "0.9", MODEL))
    use_case = _use_case(spy)
    use_case.chunk_book = lambda structure: []
    error = _error_of(use_case)
    assert "no indexable fragments" in error
    assert failed_attempt_state("failed", error) == "failed"


@pytest.mark.parametrize("error", [
    "HTML unavailable:\n  https://www.gutenberg.org/x -> 503 Server Error",
    "connection to server at \"localhost\" failed",
    "Unexpected Response: 500 (Internal Server Error) qdrant",
    "the job was cancelled",
    "",
])
def test_every_other_failure_is_transient(error) -> None:
    assert failed_attempt_state("failed", error) == "error"


@pytest.mark.parametrize("state", ["cancelled", "queued", "running", None])
def test_a_cancelled_or_unfinished_ingest_is_transient(state) -> None:
    # Even with a coverage-like text: only a failed ingest says the book is the cause.
    assert failed_attempt_state(state, "coverage 42.0% below 90%.") == "error"
