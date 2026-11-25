"""ConceptReader against the real Postgres: search by alias and by a merged
label (synthetic concepts), and positions grouped by who holds them (56852)."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.anchor import concept_key
from domain.annotation.drafts import ClaimDraft, ConceptDraft
from domain.thoughts.mind import author_name
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.annotation_repository import (
    AnnotationRepository,
)
from infrastructure.persistence.postgres.repositories.concept_reader import ConceptReader

BOOK_A, BOOK_B = 990_021, 990_022
DURATION = "ZZ Test Duration 990021"
REAL = "ZZ Test Real Duration 990021"


def _wipe() -> None:
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = ANY(%s)", ([BOOK_A, BOOK_B],))
        connection.execute("DELETE FROM concept WHERE key LIKE 'zz test % 990021'")
        connection.execute("DELETE FROM concept_merge WHERE key LIKE 'zz test % 990021'")


@pytest.fixture
def synthetic():
    _wipe()
    with connect() as connection:
        for book_id in (BOOK_A, BOOK_B):
            connection.execute(
                "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))
    repo = AnnotationRepository()
    for book_id, label, aliases in ((BOOK_A, DURATION, ("zz test procrastinação 990021",)),
                                    (BOOK_B, REAL, ())):
        run = repo.start_run(book_id, "p", "m", "v1", 1)
        repo.save_fragment(run, book_id, "1.p1", "sha",
                           [ConceptDraft(label, "", aliases, "q one two")],
                           [ClaimDraft("t", "asserts", "author", "", "q one two", (label,))])
    ids = {}
    with connect() as connection:
        for label in (DURATION, REAL):
            ids[label] = connection.execute(
                "SELECT id FROM concept WHERE key = %s", (concept_key(label),)).fetchone()[0]
    repo.merge(ids[REAL], ids[DURATION], "vector", 0.95)
    yield ids
    _wipe()


def test_search_matches_alias_and_merged_label(synthetic) -> None:
    reader = ConceptReader()
    keep = synthetic[DURATION]
    for q in ("zz test procrastinação 990021", REAL, "zz test dur"):
        found = [c["id"] for c in reader.search(concept_key(q))]
        assert found[:1] == [keep], q
    hit = reader.search(concept_key(DURATION))[0]
    assert hit["books"] == 2 and hit["claims"] == 2


def test_merged_id_resolves_to_the_survivor(synthetic) -> None:
    reader = ConceptReader()
    assert reader.canonical(synthetic[REAL]) == synthetic[DURATION]
    assert reader.canonical(synthetic[DURATION]) == synthetic[DURATION]
    assert reader.canonical(-1) is None


def test_positions_group_by_holder() -> None:
    with connect() as connection:
        row = connection.execute(
            "SELECT c.id, c.speaker_name, cc.concept_id FROM claim c"
            " JOIN claim_concept cc ON cc.claim_id = c.id"
            " WHERE c.book_id = 56852 AND c.speaker = 'quoted'"
            "   AND c.speaker_name ILIKE 'zen%' ORDER BY c.id LIMIT 1").fetchone()
    if row is None:
        pytest.skip("56852 has no quoted claim of Zeno with a concept")
    claim_id, speaker_name, concept_id = row
    reader = ConceptReader()
    groups = reader.positions(reader.canonical(concept_id), limit=10_000)
    holder = next(g for g in groups if claim_id in {c["id"] for c in g["claims"]})
    assert holder["author"] == author_name(speaker_name)
    assert "Bergson" not in holder["author"] and holder["book_id"] == 56852
