"""The state the ingestion table already records, and nobody reads.

`state_of` is what turns `ingestion` from a log into a decision. The
positional test below pins the SELECT-to-attribute mapping: the fake
execute captures the SQL and parses the column list, so the row returned
holds each column's own name at its position. Reordering the SELECT without
reordering the unpacking will make the test fail, not pass silently.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from types import SimpleNamespace

from domain.ingestion.ingestion_state import IngestionState
from infrastructure.persistence.postgres.repositories import ingestion_repository
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)

CHUNKER = "1.0"
MODEL = "BAAI/bge-m3"


def _selected_columns(sql: str) -> list[str]:
    """The projection of a SELECT, in order."""
    body = re.search(r"SELECT\s+(.*?)\s+FROM", sql, re.DOTALL | re.IGNORECASE)
    assert body, f"no SELECT ... FROM found in:\n{sql}"
    return [column.strip() for column in body.group(1).split(",")]


def _patch_connection(monkeypatch, fetch_return) -> None:
    """Replaces `connect` to return a self-describing row.

    If fetch_return is not None, it is expected to be built from the actual
    SELECT column list, so column order is pinned by the real SQL.
    """
    last_row = [None]  # Capture the row built from the SELECT

    def execute(sql, params=None):
        if fetch_return is not None:
            columns = _selected_columns(sql)
            last_row[0] = tuple(columns)

    def fetchone():
        return fetch_return if fetch_return is None else last_row[0]

    cursor = SimpleNamespace(execute=execute, fetchone=fetchone)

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
    # Trigger the self-describing row by passing True instead of None.
    # The _patch_connection will build the row from the actual SELECT.
    _patch_connection(monkeypatch, True)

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
