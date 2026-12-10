"""IngestionStateRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

import pytest

from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)

pytestmark = pytest.mark.live

# Three books past every id the instance's own tests use for real books.
_BOOKS = {990101: ("completed", "ok"), 990102: ("completed", "error"),
          990103: ("vectors", "ok")}


def _clean() -> None:
    with connect() as c:
        c.execute("DELETE FROM book WHERE id BETWEEN 990100 AND 990199")


@pytest.fixture
def seeded(isolated_instance):
    _clean()
    with connect() as c:
        for book_id, (stage, status) in _BOOKS.items():
            c.execute("INSERT INTO book (id, work_key, title) VALUES (%s, %s, %s)",
                      (book_id, f"test-work-{book_id}", f"Test {book_id}"))
            c.execute("INSERT INTO ingestion (book_id, stage, status, chunker_version,"
                      " model_version) VALUES (%s, %s, %s, 'test', 'test')",
                      (book_id, stage, status))
        # A book with no ingestion row at all.
        c.execute("INSERT INTO book (id, work_key, title) VALUES (990104, 'test-work-990104',"
                  " 'Test 990104')")
    yield IngestionStateRepository()
    _clean()


def test_completed_ids_are_the_books_completed_ok(seeded):
    got = seeded.completed_ids()
    assert isinstance(got, set)
    assert {i for i in got if 990100 <= i < 990200} == {990101}
