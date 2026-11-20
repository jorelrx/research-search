"""`existing_windows` against a real Qdrant.

The pagination is the part no fake proves: a stub always returns the page it
was handed, while a real collection decides for itself when to hand back an
offset. Under-counting here means re-encoding a book that did not need it.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.config.settings import settings


def _book_or_skip() -> int:
    try:
        qd = client()
        collections = {c.name for c in qd.get_collections().collections}
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Qdrant: {error}")

    if settings().fragments_collection not in collections:
        pytest.skip("fragments collection does not exist")

    points, _ = qd.scroll(collection_name=settings().fragments_collection,
                          limit=1, with_payload=["book_id"], with_vectors=False)
    if not points:
        pytest.skip("no vectors ingested")
    return points[0].payload["book_id"]


def test_the_inventory_counts_every_point_of_the_book() -> None:
    book_id = _book_or_skip()

    counts = FragmentVectorRepository().existing_windows(book_id)

    from qdrant_client import models
    total = client().count(
        collection_name=settings().fragments_collection,
        count_filter=models.Filter(must=[
            models.FieldCondition(key="book_id",
                                  match=models.MatchValue(value=book_id))
        ]),
        exact=True,
    ).count

    assert sum(counts.values()) == total
    assert counts, "a book with points must have paths"


def test_an_unknown_book_has_an_empty_inventory() -> None:
    _book_or_skip()

    assert FragmentVectorRepository().existing_windows(999_999_999) == {}
