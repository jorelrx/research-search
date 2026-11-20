"""Counting zeroed dense vectors, against a real Qdrant.

A zero vector is invisible to every count the system already keeps: the point
exists, the payload is right, `GET /books` says `completed`. The only way to
see it is to look at the vector. This pins the looking.

Written against a throwaway collection rather than production's, so it proves
the counter itself and stays green whatever shape the acervo is in — the
assertion that production is *healthy* lives in test_dense_integrity_live.py.
"""
from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.live

from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)

DIMENSIONS = 8


@pytest.fixture
def collection():
    from qdrant_client import models

    try:
        qd = client()
        qd.get_collections()
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Qdrant: {error}")

    name = f"zz_test_{uuid.uuid4().hex[:8]}"
    qd.create_collection(
        name,
        vectors_config={"dense": models.VectorParams(
            size=DIMENSIONS, distance=models.Distance.COSINE)},
        sparse_vectors_config={"sparse": models.SparseVectorParams()},
    )
    try:
        yield name
    finally:
        qd.delete_collection(name)


def _write(collection: str, book_id: int, healthy: int, zeroed: int) -> None:
    from qdrant_client import models

    points = []
    for index in range(healthy + zeroed):
        dense = [0.0] * DIMENSIONS if index >= healthy else [0.5] * DIMENSIONS
        points.append(models.PointStruct(
            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{book_id}:{index}")),
            vector={"dense": dense,
                    "sparse": models.SparseVector(indices=[1], values=[0.5])},
            payload={"book_id": book_id, "path": f"1.f{index}"},
        ))
    client().upsert(collection, points=points, wait=True)


def test_a_healthy_book_counts_no_zeros(collection) -> None:
    _write(collection, book_id=11, healthy=5, zeroed=0)

    zeroed, inspected = FragmentVectorRepository(collection=collection).zero_dense(11)

    assert (zeroed, inspected) == (0, 5)


def test_a_dead_book_counts_every_point(collection) -> None:
    """What the acervo looked like on 2026-08-24: 100% of the points."""
    _write(collection, book_id=11, healthy=0, zeroed=6)

    zeroed, inspected = FragmentVectorRepository(collection=collection).zero_dense(11)

    assert (zeroed, inspected) == (6, 6)


def test_partial_corruption_is_counted_not_rounded_away(collection) -> None:
    """2026-08-03 was 9.8% of the points, in whole upsert batches. A check that
    only answered yes/no on the whole book would have called this healthy."""
    _write(collection, book_id=11, healthy=7, zeroed=3)

    zeroed, inspected = FragmentVectorRepository(collection=collection).zero_dense(11)

    assert (zeroed, inspected) == (3, 10)


def test_the_count_is_per_book(collection) -> None:
    _write(collection, book_id=11, healthy=4, zeroed=0)
    _write(collection, book_id=1656, healthy=0, zeroed=4)

    repository = FragmentVectorRepository(collection=collection)

    assert repository.zero_dense(11) == (0, 4)
    assert repository.zero_dense(1656) == (4, 4)


def test_a_limit_stops_early_and_says_how_much_it_saw(collection) -> None:
    """`GET /books` runs this for every book on every call; reading 14853
    vectors of 1024 floats each to draw a table is not worth it."""
    _write(collection, book_id=11, healthy=0, zeroed=20)

    zeroed, inspected = FragmentVectorRepository(collection=collection).zero_dense(
        11, limit=5)

    assert inspected == 5, "the limit must cap what is read, not what is reported"
    assert zeroed == 5


def test_without_a_book_it_reads_the_whole_collection(collection) -> None:
    """`acervo infra status` asks one question about the index, not twenty."""
    _write(collection, book_id=11, healthy=4, zeroed=0)
    _write(collection, book_id=1656, healthy=0, zeroed=3)

    zeroed, inspected = FragmentVectorRepository(collection=collection).zero_dense()

    assert (zeroed, inspected) == (3, 7)
