"""GapAnalysisRepository and `GrowthBooks.gap_books` against the throwaway
instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

import pytest

from domain.growth.books import Attempt
from domain.growth.ports import GapAnalysisStore
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.gap_analysis_repository import (
    GapAnalysisRepository,
)
from infrastructure.persistence.postgres.repositories.growth_book_repository import (
    GrowthBookRepository,
)

pytestmark = pytest.mark.live

GAP = 987001


def _clean():
    with connect() as c:
        c.execute("DELETE FROM gap_analysis WHERE job_id LIKE 'test-%'")
        c.execute("DELETE FROM growth_attempt WHERE book_id >= 990000")
        c.execute("DELETE FROM gap WHERE label = 'test-analysis'")
        c.execute("DELETE FROM book WHERE id >= 990000")


@pytest.fixture
def repo(isolated_instance):
    _clean()
    yield GapAnalysisRepository()
    _clean()


def _row(question, path, rank, **extra):
    return {"question": question, "question_norm": question.lower(), "path": path,
            "rank": rank, "deep_rank": extra.get("deep_rank"), "empty": extra.get("empty", False),
            "unavailable": extra.get("unavailable", False),
            "took_ms": 12, "top": [[1, "a"], [2, "b"]], "causes": extra.get("causes", [])}


def test_the_repository_implements_its_port():
    missing = [m for m in vars(GapAnalysisStore)
               if not m.startswith("_") and not hasattr(GapAnalysisRepository, m)]
    assert missing == []


def test_an_analysis_round_trips_with_its_rows(repo):
    assert repo.last(GAP) is None
    rows = [_row("Q1", "dense", None, deep_rank=12, causes=["dense_deep"]),
            _row("Q1", "claim", 2), _row("Q1", "active", "unknown", empty=True),
            _row("Q1", "active+claim", "unknown", empty=True, unavailable=True)]
    analysis_id = repo.save("test-j1", GAP, "baseline", "f1", 3, [[11, "pending"]],
                            {"served_by": ["claim"]}, rows)
    mark, at = repo.last(GAP)
    assert mark == "f1" and at.tzinfo is not None
    (got,) = repo.for_gap(GAP)
    assert got["id"] == analysis_id and got["job_id"] == "test-j1"
    assert (got["stage"], got["fingerprint"], got["config_version"]) == ("baseline", "f1", 3)
    assert got["books"] == [[11, "pending"]] and got["summary"] == {"served_by": ["claim"]}
    by_path = {r["path"]: r for r in got["rows"]}
    assert by_path["dense"]["rank"] is None and by_path["dense"]["deep_rank"] == 12
    assert by_path["dense"]["causes"] == ["dense_deep"]
    assert by_path["claim"]["rank"] == 2 and not by_path["claim"]["unknown"]
    assert by_path["active"]["rank"] == "unknown" and by_path["active"]["unknown"]
    assert not by_path["active"]["unavailable"] and not by_path["claim"]["unavailable"]
    assert by_path["active+claim"]["rank"] == "unknown" and by_path["active+claim"]["unavailable"]
    assert by_path["active"]["empty"] and by_path["claim"]["top"] == [[1, "a"], [2, "b"]]
    assert by_path["claim"]["took_ms"] == 12 and by_path["claim"]["question"] == "Q1"


def test_latest_is_the_newest_analysis_per_gap_and_stage(repo):
    first = repo.save("test-j1", GAP, "baseline", "f1", None, [], {}, [_row("q", "dense", 1)])
    second = repo.save("test-j2", GAP, "baseline", "f2", None, [], {}, [_row("q", "dense", 2)])
    mind = repo.save("test-j2", GAP, "after_mind", "f3", None, [], {}, [])
    other = repo.save("test-j2", GAP + 1, "baseline", "f4", None, [], {}, [])
    got = repo.latest([GAP])
    assert [(a["id"], a["stage"]) for a in got] == [(second, "baseline"), (mind, "after_mind")]
    assert got[0]["rows"][0]["rank"] == 2 and got[1]["rows"] == []
    every = {a["id"] for a in repo.latest()}
    assert {second, mind, other} <= every and first not in every
    assert repo.last(GAP)[0] == "f3"
    assert [a["id"] for a in repo.for_gap(GAP, limit=2)] == [mind, second]


def test_the_stage_is_checked_against_its_vocabulary(repo):
    import psycopg

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        repo.save("test-j1", GAP, "later", "f", None, [], {}, [])


def _book(book_id: int) -> None:
    with connect() as c:
        c.execute("INSERT INTO book (id, work_key, title) VALUES (%s, 'test', 't')", (book_id,))


def test_gap_books_are_the_completed_attempts_newest_first_with_their_mind(repo):
    books = GrowthBookRepository()
    with connect() as c:
        gap_id = c.execute("INSERT INTO gap (label, centroid) VALUES ('test-analysis', '{0}')"
                           " RETURNING id").fetchone()[0]
    for book_id in (990001, 990002):
        _book(book_id)
    books.mind_ingested(990001, annotated=True)
    ids = {}
    for book_id, state in ((990001, "completed"), (990002, "completed"), (990003, "failed"),
                           (990004, "completed")):
        ids[book_id] = books.start_attempt(Attempt(gap_id, book_id, "demand", cycle_id="test-c"))
        books.finish_attempt(ids[book_id], state)
    # 990004 has no book row (removed): no mind phase.
    with connect() as c:
        c.execute("UPDATE growth_attempt SET finished_at = now() - interval '1 day'"
                  " WHERE id = %s", (ids[990001],))
    assert books.gap_books(gap_id) == [(990004, None), (990002, None), (990001, "annotated")]
    assert books.gap_books(gap_id + 100000) == []
