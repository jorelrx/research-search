"""The state the ingestion table already records, and nobody reads.

`state_of` is what turns `ingestion` from a log into a decision. The
positional test below is the same guard `test_fragment_repository.py` uses:
feed a row whose value at position i IS the column name at position i, and
every attribute must come back holding its own name. Reordering the SELECT
without reordering the unpacking is otherwise silent.
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from domain.ingestion.ingestion_state import IngestionState
from infrastructure.persistence.postgres.repositories import ingestion_repository
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)

CHUNKER = "1.0"
MODEL = "BAAI/bge-m3"


def _patch_connection(monkeypatch, row) -> None:
    """Replaces `connect` with one that always answers `row` to fetchone."""
    cursor = SimpleNamespace(execute=lambda *args, **kwargs: None,
                             fetchone=lambda: row)

    @contextmanager
    def cursor_context():
        yield cursor

    connection = SimpleNamespace(cursor=cursor_context)

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(ingestion_repository, "connect", connect)


def test_a_book_that_was_never_ingested_has_no_state(monkeypatch) -> None:
    _patch_connection(monkeypatch, None)

    assert IngestionStateRepository().state_of(1656) is None


def test_every_column_lands_in_its_own_attribute(monkeypatch) -> None:
    _patch_connection(monkeypatch,
                      ("stage", "status", "chunker_version", "model_version"))

    state = IngestionStateRepository().state_of(1656)

    assert state == IngestionState(
        book_id=1656, stage="stage", status="status",
        chunker_version="chunker_version", model_version="model_version")


def test_completed_with_the_same_versions_is_nothing_left_to_do() -> None:
    state = IngestionState(1656, "completed", "ok", CHUNKER, MODEL)

    assert state.completed_with(CHUNKER, MODEL)


def test_a_stage_short_of_completed_is_not_done() -> None:
    state = IngestionState(1656, "text", "ok", CHUNKER, MODEL)

    assert not state.completed_with(CHUNKER, MODEL)
    assert state.versions_match(CHUNKER, MODEL)


def test_a_failed_completion_is_not_a_completion() -> None:
    state = IngestionState(1656, "completed", "error", CHUNKER, MODEL)

    assert not state.completed_with(CHUNKER, MODEL)


def test_a_different_chunker_invalidates_everything() -> None:
    state = IngestionState(1656, "completed", "ok", "0.9", MODEL)

    assert not state.versions_match(CHUNKER, MODEL)
    assert not state.completed_with(CHUNKER, MODEL)


def test_a_different_model_invalidates_everything() -> None:
    state = IngestionState(1656, "completed", "ok", CHUNKER, "BAAI/bge-m3-old")

    assert not state.versions_match(CHUNKER, MODEL)
    assert not state.completed_with(CHUNKER, MODEL)
