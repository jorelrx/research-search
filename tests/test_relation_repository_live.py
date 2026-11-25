"""RelationRepository against the real Postgres, on synthetic books only."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.drafts import ClaimDraft, ConceptDraft
from domain.relations.drafts import (
    ClaimRef, PairInput, RelationDraft, Side, claims_fingerprint, pair_key,
)
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.annotation_repository import (
    AnnotationRepository,
)
from infrastructure.persistence.postgres.repositories.relation_repository import (
    RelationRepository,
)

BOOK_A, BOOK_B = 990_011, 990_012
LABEL = "zz test relation 990011"


def _wipe() -> None:
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = ANY(%s)", ([BOOK_A, BOOK_B],))
        connection.execute("DELETE FROM concept WHERE key = %s", (LABEL,))


@pytest.fixture
def repos():
    _wipe()
    with connect() as connection:
        for book_id in (BOOK_A, BOOK_B):
            connection.execute(
                "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))
    yield AnnotationRepository(), RelationRepository()
    _wipe()


def _annotate(annotations, book_id: int) -> int:
    run = annotations.start_run(book_id, "p", "m", "v1", 1)
    annotations.save_fragment(
        run, book_id, "1.p1", "sha",
        [ConceptDraft(LABEL, "relação", (), "q one two")],
        [ClaimDraft("afirmação", "asserts", "author", "", "a literal quote", (LABEL,))])
    with connect() as connection:
        return connection.execute(
            "SELECT id FROM claim WHERE book_id = %s", (book_id,)).fetchone()[0]


def _side(book_id: int, claim_id: int) -> Side:
    claim = ClaimRef(claim_id, book_id, "1.p1", "afirmação", "asserts", "author",
                     "", "a literal quote", frozenset({1}), ((1, LABEL),))
    return Side(book_id, "1.p1", "text", "", (), (claim,))


def test_relations_cascade_with_their_claims(repos) -> None:
    annotations, relations = repos
    claim_a, claim_b = _annotate(annotations, BOOK_A), _annotate(annotations, BOOK_B)
    a, b = _side(BOOK_A, claim_a), _side(BOOK_B, claim_b)
    pair = PairInput(pair_key(a, b), a, b, 0.7, (LABEL,))
    old = claims_fingerprint(a, b)
    run = relations.start_run(BOOK_A, "p", "m", "r1", 1)
    relations.save_pair(run, pair, old, [RelationDraft(
        pair.key, claim_a, claim_b, "opposes", "quote a here", "quote b here", "n")])
    assert relations.done("r1") == {pair.key: old}

    _annotate(annotations, BOOK_A)  # reannotation: claim_a is replaced
    with connect() as connection:
        left = connection.execute(
            "SELECT count(*) FROM claim_relation WHERE claim_b = %s",
            (claim_b,)).fetchone()[0]
    assert left == 0
    assert relations.done("r1") == {pair.key: old}

    relations.finish_run(run, "completed", {"pairs_done": 1, "pairs_failed": 0,
                                            "relations_kept": 1, "relations_rejected": 0})
    assert relations.summary(BOOK_A)["runs"][0]["relations_kept"] == 1


def test_failed_pair_is_not_done(repos) -> None:
    annotations, relations = repos
    claim_a, claim_b = _annotate(annotations, BOOK_A), _annotate(annotations, BOOK_B)
    a, b = _side(BOOK_A, claim_a), _side(BOOK_B, claim_b)
    run = relations.start_run(BOOK_A, "p", "m", "r1", 1)
    relations.mark_failed(run, pair_key(a, b), claims_fingerprint(a, b), "boom")
    assert pair_key(a, b) not in relations.done("r1")


def test_authors_overlap_counts_authors_only(repos) -> None:
    _, relations = repos
    with connect() as connection:
        connection.execute(
            "INSERT INTO author (slug, name) VALUES ('zz-test-990011', 'Zz Test')"
            " ON CONFLICT DO NOTHING")
        connection.execute(
            "INSERT INTO book_author (book_id, slug, contribution) VALUES"
            " (%s, 'zz-test-990011', 'author'), (%s, 'zz-test-990011', 'translator')",
            (BOOK_A, BOOK_B))
    assert relations.authors_overlap(BOOK_A, BOOK_B) is False
    with connect() as connection:
        connection.execute(
            "INSERT INTO book_author (book_id, slug, contribution) VALUES"
            " (%s, 'zz-test-990011', 'author')", (BOOK_B,))
    assert relations.authors_overlap(BOOK_A, BOOK_B) is True
    with connect() as connection:
        connection.execute("DELETE FROM book_author WHERE slug = 'zz-test-990011'")
        connection.execute("DELETE FROM author WHERE slug = 'zz-test-990011'")
