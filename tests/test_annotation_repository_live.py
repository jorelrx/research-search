"""AnnotationRepository against the real Postgres, on synthetic books only."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.drafts import ClaimDraft, ConceptDraft
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.annotation_repository import (
    AnnotationRepository,
)

BOOK_A, BOOK_B = 990_001, 990_002
SYNTHETIC_KEYS = ("free will", "determinism")


def _wipe() -> None:
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = ANY(%s)", ([BOOK_A, BOOK_B],))
        connection.execute("DELETE FROM concept WHERE key = ANY(%s)",
                           (list(SYNTHETIC_KEYS),))


@pytest.fixture
def repo():
    _wipe()
    with connect() as connection:
        for book_id in (BOOK_A, BOOK_B):
            connection.execute(
                "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))
    yield AnnotationRepository()
    _wipe()


def _count(table: str, book_id: int) -> int:
    with connect() as connection:
        return connection.execute(
            f"SELECT count(*) FROM {table} WHERE book_id = %s", (book_id,)).fetchone()[0]


def _claim(text: str, concepts=("Free Will",)) -> ClaimDraft:
    return ClaimDraft(text, "asserts", "author", "", "a literal quote here", tuple(concepts))


def test_concept_resolves_across_books_by_normalised_label(repo) -> None:
    run_a = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    run_b = repo.start_run(BOOK_B, "p", "m", "v1", 1)
    repo.save_fragment(run_a, BOOK_A, "1.p1", "sha", [
        ConceptDraft("Free Will", "livre-arbítrio", ("arbítrio livre",), "q one two")], [])
    repo.save_fragment(run_b, BOOK_B, "1.p1", "sha", [
        ConceptDraft("free-will", "", ("vontade livre",), "q one two")], [])
    with connect() as connection:
        concepts = connection.execute(
            "SELECT id, label_pt FROM concept WHERE key = 'free will'").fetchall()
        aliases = {r[0] for r in connection.execute(
            "SELECT alias FROM concept_alias WHERE concept_id = %s",
            (concepts[0][0],)).fetchall()}
        links = connection.execute(
            "SELECT count(*) FROM fragment_concept WHERE concept_id = %s",
            (concepts[0][0],)).fetchone()[0]
    assert len(concepts) == 1 and concepts[0][1] == "livre-arbítrio"
    assert links == 2
    assert aliases == {"arbítrio livre", "vontade livre"}


def test_save_fragment_replaces_previous_annotation(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    concept = ConceptDraft("Free Will", "livre-arbítrio", (), "q one two")
    repo.save_fragment(run, BOOK_A, "1.p1", "sha1", [concept], [_claim("first")])
    repo.save_fragment(run, BOOK_A, "1.p1", "sha2", [concept], [_claim("second")])
    summary = repo.summary(BOOK_A)
    assert [c["text_pt"] for c in summary["claims"]] == ["second"]
    assert summary["claims"][0]["concepts"] == ["Free Will"]
    assert repo.done(BOOK_A, "v1") == {"1.p1": "sha2"}
    assert repo.done(BOOK_A, "v2") == {}


def test_prune_drops_vanished_and_changed(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 3)
    other = repo.start_run(BOOK_B, "p", "m", "v1", 1)
    for path in ("1.p1", "1.p2", "1.p3"):
        repo.save_fragment(run, BOOK_A, path, "sha1", [], [_claim(path, ())])
    repo.save_fragment(other, BOOK_B, "1.p2", "sha1", [], [_claim("b", ())])
    removed = repo.prune(BOOK_A, {"1.p1": "sha1", "1.p3": "changed"})
    assert removed == 2
    assert repo.done(BOOK_A, "v1") == {"1.p1": "sha1"}
    assert _count("claim", BOOK_A) == 1
    assert repo.done(BOOK_B, "v1") == {"1.p2": "sha1"}


def test_delete_book_cascades(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    repo.save_fragment(run, BOOK_A, "1.p1", "sha", [
        ConceptDraft("Determinism", "determinismo", (), "q one two")],
        [_claim("x", ("Determinism",))])
    repo.mark_failed(run, BOOK_A, "1.p2", "sha", "boom")
    repo.finish_run(run, "partial", {"fragments_done": 1, "fragments_failed": 1})
    assert repo.summary(BOOK_A)["fragments"] == {"ok": 1, "error": 1}
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = %s", (BOOK_A,))
        remaining = connection.execute(
            "SELECT count(*) FROM concept WHERE key = 'determinism'").fetchone()[0]
    for table in ("annotation_run", "fragment_annotation", "fragment_concept", "claim"):
        assert _count(table, BOOK_A) == 0, table
    assert remaining == 1
