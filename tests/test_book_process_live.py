"""The SQL behind `GET /books/{id}/process`, `mind_phase` and `for_book`, on
the disposable instance (ACERVO_VERSION=0.0.98). Self-cleaning."""
from __future__ import annotations

import pytest

from infrastructure.persistence.postgres.connection import connect

pytestmark = pytest.mark.live

BOOK = 990001


@pytest.fixture
def seeded(isolated_instance):
    with connect() as c:
        c.execute("DELETE FROM book WHERE id = %s", (BOOK,))
        c.execute("DELETE FROM gap_analysis WHERE job_id = 'live-4b'")
        c.execute("INSERT INTO book (id, work_key, title) VALUES (%s, 'live4b', 'Live 4b')",
                  (BOOK,))
        c.execute("INSERT INTO book_mind (book_id, phase) VALUES (%s, 'annotated')", (BOOK,))
    yield
    with connect() as c:
        c.execute("DELETE FROM book WHERE id = %s", (BOOK,))
        c.execute("DELETE FROM gap_analysis WHERE job_id = 'live-4b'")


def test_mind_phase_in_the_catalogue(seeded):
    from infrastructure.persistence.postgres.repositories.book_repository import BookRepository
    repo = BookRepository()
    assert repo.catalogue_for(BOOK)["mind_phase"] == "annotated"
    assert repo.catalogue_for_all()[BOOK]["mind_phase"] == "annotated"


def test_process_counts_and_mind(seeded):
    from infrastructure.persistence.postgres.repositories.book_process_repository import (
        BookProcessRepository,
    )
    repo = BookProcessRepository()
    assert repo.mind(BOOK)["phase"] == "annotated"
    assert repo.mind(BOOK + 1) is None
    assert repo.annotation(BOOK, "a3", 40) == {"eligible": 0, "ok": 0, "error": 0, "pending": 0}
    assert repo.relations(BOOK) == {"pairs": 0, "ok": 0, "failed": 0}


def test_analyses_that_include_the_book(seeded):
    from infrastructure.persistence.postgres.repositories.gap_analysis_repository import (
        GapAnalysisRepository,
    )
    repo = GapAnalysisRepository()
    mine = repo.save("live-4b", 1, "baseline", "f", None, [[BOOK, "pending"], [5, "x"]], {}, [])
    repo.save("live-4b", 2, "baseline", "g", None, [[BOOK + 1, "pending"]], {}, [])
    found = repo.for_book(BOOK)
    assert [(a["id"], a["gap_id"], a["stage"]) for a in found] == [(mine, 1, "baseline")]
