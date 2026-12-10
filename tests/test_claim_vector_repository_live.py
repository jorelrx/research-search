"""The claim index against a real Qdrant and Postgres that may be written: the
throwaway acervo (`ACERVO_VERSION=0.0.98`, `tools/test_instance.py up`).
Against any other version every test here skips (`isolated_instance`).

The repository runs over a collection of its own (`claims_<version>_test`),
dropped at the end; the version's real `claims_<version>` is only checked to
exist (`create_collections` made it). Vectors are fake: no model is loaded.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from application.growth.sync_claim_vectors import SyncClaimVectors
from application.retrieval.mind_strategies import ClaimStrategy
from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.claim_source import (
    PostgresClaimSource,
)
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.claim_vector_repository import (
    ClaimVectorRepository,
)
from shared.exceptions import ZeroDenseVector

BOOK_A, BOOK_B = 990_031, 990_032


def _unit(i: int) -> list[float]:
    vector = [0.0] * settings().dense_dim
    vector[i] = 1.0
    return vector


@pytest.fixture
def repo(isolated_instance):
    repository = ClaimVectorRepository(collection=settings().claims_collection + "_test")
    if client().collection_exists(repository.collection):
        client().delete_collection(repository.collection)
    yield repository
    if client().collection_exists(repository.collection):
        client().delete_collection(repository.collection)


def test_the_version_has_its_claim_collection(isolated_instance):
    assert client().collection_exists(settings().claims_collection)


def test_upsert_nearest_filter_delete(repo):
    repo.ensure()
    repo.ensure()                                  # idempotent
    assert repo.ids() == set()
    repo.upsert([(1, BOOK_A, "1.p1", _unit(0)),
                 (2, BOOK_A, "1.p2", [0.6, 0.8] + [0.0] * (settings().dense_dim - 2)),
                 (3, BOOK_B, "2.p1", _unit(1))])
    assert repo.ids() == {1, 2, 3}
    hits = repo.nearest(_unit(0), 64, None)
    assert [(b, p) for b, p, _ in hits][:2] == [(BOOK_A, "1.p1"), (BOOK_A, "1.p2")]
    assert hits[0][2] == pytest.approx(1.0) and hits[1][2] == pytest.approx(0.6)
    only_b = repo.nearest(_unit(0), 64, [BOOK_B])
    assert [(b, p) for b, p, _ in only_b] == [(BOOK_B, "2.p1")]
    # Through the strategy: the fragment scores the best of its claims.
    results = ClaimStrategy(repo).execute(Query(text="q", dense=_unit(1)), Filters(), 10)
    assert (results[0].book_id, results[0].path) == (BOOK_B, "2.p1")
    repo.delete([1, 3])
    assert repo.ids() == {2}


def test_a_zero_vector_is_refused(repo):
    repo.ensure()
    with pytest.raises(ZeroDenseVector):
        repo.upsert([(1, BOOK_A, "1.p1", [0.0] * settings().dense_dim)])
    assert repo.ids() == set()


def test_a_missing_collection_raises_on_nearest(repo):
    with pytest.raises(Exception):
        repo.nearest(_unit(0), 64, None)


class _Embedder:
    def encode_documents(self, texts):
        return [_unit(len(t) % 8) for t in texts], [{} for _ in texts]


CONCEPT_KEY = "zz test claim index 990031"


def _wipe() -> None:
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = ANY(%s)", ([BOOK_A, BOOK_B],))
        connection.execute("DELETE FROM concept WHERE key = %s", (CONCEPT_KEY,))


def _books_and_claims(rows) -> list[int]:
    with connect() as connection:
        for book_id in (BOOK_A, BOOK_B):
            connection.execute(
                "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))
        return [connection.execute(
            "INSERT INTO claim (book_id, path, text_pt, stance, speaker, quote)"
            " VALUES (%s,%s,%s,'asserts','author','a b c') RETURNING id",
            (book_id, path, text)).fetchone()[0] for book_id, path, text in rows]


def test_positions_filter_books_before_the_limit(isolated_instance):
    from infrastructure.persistence.postgres.repositories.concept_reader import (
        ConceptReader,
    )
    _wipe()
    try:
        ids = _books_and_claims([(BOOK_A, "1.p1", "a"), (BOOK_A, "1.p2", "b"),
                                 (BOOK_A, "1.p3", "c"), (BOOK_B, "2.p1", "d")])
        with connect() as connection:
            cid = connection.execute(
                "INSERT INTO concept (key, label_en) VALUES (%s, 'ZZ') RETURNING id",
                (CONCEPT_KEY,)).fetchone()[0]
            for claim_id in ids:
                connection.execute("INSERT INTO claim_concept (claim_id, concept_id)"
                                   " VALUES (%s, %s)", (claim_id, cid))
        reader = ConceptReader()
        unfiltered = reader.positions(cid, 2)
        assert {g["book_id"] for g in unfiltered} == {BOOK_A}     # B cut by the limit
        only_b = reader.positions(cid, 2, book_ids=[BOOK_B])
        assert [(g["book_id"], [c["path"] for c in g["claims"]]) for g in only_b] == [
            (BOOK_B, ["2.p1"])]
    finally:
        _wipe()


def test_sync_from_the_claim_table(repo):
    _wipe()
    try:
        with connect() as connection:
            for book_id in (BOOK_A, BOOK_B):
                connection.execute(
                    "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                    (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))
            ids = [connection.execute(
                "INSERT INTO claim (book_id, path, text_pt, stance, speaker, quote)"
                " VALUES (%s,%s,%s,'asserts','author','a b c') RETURNING id",
                (book_id, path, text)).fetchone()[0]
                for book_id, path, text in ((BOOK_A, "1.p1", "um"), (BOOK_A, "1.p2", "dois"),
                                            (BOOK_B, "2.p1", "tres"))]
        source = PostgresClaimSource()
        assert set(ids) <= source.ids()
        rows = source.claims_by_ids([ids[1], ids[0], 10**15])
        assert [row[0] for row in rows] == ids[:2]           # by id; unknown id absent
        assert rows[0][1:] == (BOOK_A, "1.p1", "um")
        assert source.claims_by_ids([]) == []

        sync = SyncClaimVectors(source, repo, _Embedder(), batch=2)
        first = sync()
        assert first["added"] >= 3 and set(ids) <= repo.ids()
        assert sync() == {"added": 0, "removed": 0, "total": first["total"]}

        with connect() as connection:
            connection.execute("DELETE FROM claim WHERE id = %s", (ids[0],))
        assert sync() == {"added": 0, "removed": 1, "total": first["total"] - 1}
        assert ids[0] not in repo.ids()
    finally:
        _wipe()
