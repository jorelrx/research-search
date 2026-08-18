"""What `acervo ingest` decides before it does any work.

The table already recorded stage, chunker and model; nothing read it, so
running the command twice paid for every embedding twice. These tests pin the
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
    def store(self, fragments: list[Fragment]) -> int:
        self.vectorised += 1
        return 4

    # BookWriter / BookStructureWriter / FragmentWriter
    def save(self, book) -> None: ...
    def save_structure(self, structure, fragments) -> None: ...
    def save_many(self, fragments) -> int: return len(fragments)


def _use_case(spy: Spy) -> IngestBook:
    return IngestBook(
        fetch_book=spy.fetch, chunk_book=spy.chunk, books=spy,
        structure_writer=spy, fragments=spy, store_vectors=spy.store,
        state=spy, state_reader=spy, remove_book=spy.remove,
        chunker_version=CHUNKER, model_version=MODEL, min_coverage=0.90,
    )


def test_a_completed_book_with_the_same_versions_is_not_touched() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))

    result = _use_case(spy)(BOOK)

    assert result["skipped"] is True
    assert spy.fetched == []
    assert spy.vectorised == 0
    assert spy.removed == []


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


def test_a_different_chunker_wipes_the_book_first() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", "0.9", MODEL))

    _use_case(spy)(BOOK)

    assert spy.removed == [BOOK]
    assert spy.fetched == [BOOK]


def test_a_different_model_wipes_the_book_first() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, "BAAI/bge-m3-old"))

    _use_case(spy)(BOOK)

    assert spy.removed == [BOOK]
    assert spy.fetched == [BOOK]


def test_reingest_wipes_and_redoes_a_book_that_was_complete() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))

    result = _use_case(spy)(BOOK, reingest=True)

    assert result["skipped"] is False
    assert spy.removed == [BOOK]
    assert spy.vectorised == 1


def test_low_coverage_stops_the_ingestion() -> None:
    spy = Spy(None, coverage=0.42)

    with pytest.raises(InsufficientCoverage):
        _use_case(spy)(BOOK)

    assert spy.vectorised == 0


def test_reingest_also_opens_the_coverage_gate() -> None:
    spy = Spy(None, coverage=0.42)

    _use_case(spy)(BOOK, reingest=True)

    assert spy.vectorised == 1
