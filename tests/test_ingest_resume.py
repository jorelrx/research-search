"""What `IngestBook` decides before it does any work.

The table already recorded stage, chunker and model; nothing read it, so
running the ingest twice paid for every embedding twice. These tests pin the
four outcomes: skip, resume, wipe-and-redo, and plain ingest.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from application.ingestion.ingest_book import IngestBook
from domain.chunking.fragment import Fragment
from domain.ingestion.ingestion_state import IngestionState
from shared.exceptions import InsufficientCoverage

BOOK = 1656
CHUNKER = "1.0"
MODEL = "BAAI/bge-m3"


def _structure(coverage: float = 0.99):
    return SimpleNamespace(
        id=BOOK, title="Apology",
        diagnostics=SimpleNamespace(text_coverage=coverage, strategy="toc",
                                    confidence=0.91, warnings=[]),
    )


def _fragment() -> Fragment:
    return Fragment(book_id=BOOK, path="2.f1", work_key="apology|plato",
                    global_order=0, text="Socrates speaks.", breadcrumb="Apology",
                    word_count=3)


class Spy:
    """One recorder for every collaborator IngestBook drives."""

    def __init__(self, state: IngestionState | None, coverage: float = 0.99) -> None:
        self.state = state
        self.coverage = coverage
        self.fetched: list[int] = []
        self.removed: list[int] = []
        self.vectorised = 0
        self.forced = False
        self.book_vectorised: list[int] = []
        self.marked: list[tuple[int, str, str]] = []

    # IngestionStateReader
    def state_of(self, book_id: int) -> IngestionState | None:
        return self.state

    # IngestionStateWriter
    def mark_stage(self, book_id: int, stage: str, status: str,
                   error: str | None = None) -> None:
        self.marked.append((book_id, stage, status))

    # RemoveBook
    def remove(self, book_id: int) -> None:
        self.removed.append(book_id)

    # FetchBook
    def fetch(self, book_id: int):
        self.fetched.append(book_id)
        return SimpleNamespace(id=book_id), _structure(self.coverage)

    # ChunkBook
    def chunk(self, structure) -> list[Fragment]:
        return [_fragment()]

    # StoreVectors
    def store(self, fragments: list[Fragment], *, force: bool = False) -> int:
        self.vectorised += 1
        self.forced = force
        return 4

    # StoreBookVector
    def store_book_vector(self, book_id: int) -> bool:
        self.book_vectorised.append(book_id)
        return True

    # BookWriter / BookStructureWriter / FragmentWriter
    def save(self, book) -> None: ...
    def save_structure(self, structure, fragments) -> None: ...
    def save_many(self, fragments) -> int: return len(fragments)


class SpyProgress:
    """Records progress calls so a skip can be shown to plan nothing.

    Minimal on purpose: only the methods `IngestBook` actually calls before
    and during the skip path.
    """

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def plan(self, labels: list[str]) -> None:
        self.calls.append(("plan", tuple(labels)))

    def begin_stage(self, label: str, total: int | None = None) -> None:
        self.calls.append(("begin_stage", label, total))

    def end_stage(self, summary: str = "") -> None:
        self.calls.append(("end_stage", summary))

    def note(self, text: str) -> None:
        self.calls.append(("note", text))

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


def _use_case(spy: Spy, progress: SpyProgress | None = None) -> IngestBook:
    kwargs = dict(
        fetch_book=spy.fetch, chunk_book=spy.chunk, books=spy,
        structure_writer=spy, fragments=spy, store_vectors=spy.store,
        store_book_vector=spy.store_book_vector,
        state=spy, state_reader=spy,
        chunker_version=CHUNKER, model_version=MODEL, min_coverage=0.90,
    )
    if progress is not None:
        kwargs["progress"] = progress
    return IngestBook(**kwargs)


def test_a_completed_book_with_the_same_versions_is_not_touched() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))

    result = _use_case(spy)(BOOK)

    assert result["skipped"] is True
    assert spy.fetched == []
    assert spy.vectorised == 0
    assert spy.removed == []
    assert spy.marked == []


def test_a_skipped_book_plans_and_opens_no_stages() -> None:
    """The decision runs before `progress.plan(...)`: a skip must not leave
    four pending stages drawn on a panel that never advances."""
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))
    progress = SpyProgress()

    result = _use_case(spy, progress=progress)(BOOK)

    assert result["skipped"] is True
    assert progress.names().count("plan") == 0
    assert progress.names().count("begin_stage") == 0


def test_a_book_never_ingested_runs_the_whole_pipeline() -> None:
    spy = Spy(None)

    result = _use_case(spy)(BOOK)

    assert result["skipped"] is False
    assert spy.fetched == [BOOK]
    assert spy.vectorised == 1
    assert spy.removed == []


def test_a_book_stopped_after_the_text_stage_runs_again_without_being_wiped() -> None:
    """This is the resume path: stage 4 sorts out what is missing."""
    spy = Spy(IngestionState(BOOK, "text", "ok", CHUNKER, MODEL))

    _use_case(spy)(BOOK)

    assert spy.fetched == [BOOK]
    assert spy.vectorised == 1
    assert spy.removed == []


def test_a_different_chunker_replaces_without_deleting_the_book() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", "0.9", MODEL))

    _use_case(spy)(BOOK)

    assert spy.removed == []
    assert spy.forced
    assert spy.fetched == [BOOK]


def test_a_different_model_replaces_without_deleting_the_book() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, "BAAI/bge-m3-old"))

    _use_case(spy)(BOOK)

    assert spy.removed == []
    assert spy.forced
    assert spy.fetched == [BOOK]


def test_reingest_replaces_a_complete_book_without_deleting_it() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))

    result = _use_case(spy)(BOOK, reingest=True)

    assert result["skipped"] is False
    assert spy.removed == []
    assert spy.forced
    assert spy.vectorised == 1


def test_a_wipe_does_not_run_if_fetch_fails() -> None:
    """A wipe decision must not delete a healthy book before `fetch_book` has
    had a chance to fail (network down, Gutendex 5xx, ...) -- otherwise a
    failed `reingest=True` leaves the acervo with nothing where there used to
    be a working book."""
    spy = Spy(IngestionState(BOOK, "completed", "ok", "0.9", MODEL))

    def _boom(book_id: int):
        raise ConnectionError("gutendex is down")

    spy.fetch = _boom

    with pytest.raises(ConnectionError):
        _use_case(spy)(BOOK)

    assert spy.removed == []


def test_a_wipe_does_not_run_if_coverage_is_too_low() -> None:
    """A version bump on a book that never covered enough text must refuse to
    reingest without touching what is already stored -- not delete it and
    then refuse to put anything back."""
    spy = Spy(IngestionState(BOOK, "completed", "ok", "0.9", MODEL), coverage=0.42)

    with pytest.raises(InsufficientCoverage):
        _use_case(spy)(BOOK)

    assert spy.removed == []


def test_low_coverage_stops_the_ingestion() -> None:
    spy = Spy(None, coverage=0.42)

    with pytest.raises(InsufficientCoverage):
        _use_case(spy)(BOOK)

    assert spy.vectorised == 0


def test_reingest_preserves_the_previous_book_if_chunking_fails() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))
    use_case = _use_case(spy)

    def broken_chunk(structure):
        raise RuntimeError("chunk failed")

    use_case.chunk_book = broken_chunk
    with pytest.raises(RuntimeError, match="chunk failed"):
        use_case(BOOK, reingest=True)
    assert spy.removed == []
    assert spy.vectorised == 0


def test_reingest_does_not_implicitly_accept_low_coverage() -> None:
    spy = Spy(None, coverage=0.42)
    with pytest.raises(InsufficientCoverage):
        _use_case(spy)(BOOK, reingest=True)


def test_an_empty_replacement_is_refused_without_touching_the_previous_book():
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))
    use_case = _use_case(spy)
    use_case.chunk_book = lambda structure: []
    with pytest.raises(ValueError, match="no indexable fragments"):
        use_case(BOOK, reingest=True)
    assert spy.marked == []
    assert spy.removed == []


def test_the_text_resume_marker_is_written_inside_the_text_transaction():
    spy = Spy(None)
    use_case = _use_case(spy)

    class Unit:
        active = False

        def __enter__(self):
            self.active = True

        def __exit__(self, *args):
            self.active = False

    unit = Unit()
    use_case.unit_of_work = unit
    original = spy.mark_stage

    def mark(book_id, stage, status, error=None):
        if stage == "text":
            assert unit.active
        original(book_id, stage, status, error)

    spy.mark_stage = mark
    use_case(BOOK)


def test_low_coverage_requires_an_explicit_independent_option() -> None:
    spy = Spy(None, coverage=0.42)

    _use_case(spy)(BOOK, allow_low_coverage=True)

    assert spy.vectorised == 1
