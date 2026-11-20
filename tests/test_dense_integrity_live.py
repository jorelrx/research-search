"""The dense index of the real acervo must carry no zeroed vector.

This is the acceptance check for the repair of 2026-08-24, and the alarm for
the next time. It reads every point's dense vector — slow by design, because
sampling is what let 9.8% of the index rot unnoticed in 2026-08-03 and 100% of
it in 2026-08-24.

Skips when there is no Qdrant or nothing ingested, so it never blocks a
checkout that has no stack up.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)


def _points_or_skip() -> int:
    try:
        collections = {c.name for c in client().get_collections().collections}
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Qdrant: {error}")

    if settings().fragments_collection not in collections:
        pytest.skip("fragments collection does not exist")

    total = client().count(collection_name=settings().fragments_collection).count
    if not total:
        pytest.skip("no vectors ingested")
    return total


def test_no_point_carries_a_dense_vector_of_zero_norm() -> None:
    total = _points_or_skip()

    zeroed, inspected = FragmentVectorRepository().zero_dense()

    assert inspected == total, "the scan must cover every point, not a page of them"
    assert zeroed == 0, (
        f"{zeroed} of {inspected} points carry a dense vector of zero norm. "
        "The semantic half of the search is dead and nothing else reports it: "
        "cosine against zeros is a low score, never an error. Repair: drop the "
        "collection, recreate it, then  POST /books/{id}/reindex")


def test_no_book_vector_is_zeroed() -> None:
    """Full sweep, not a sample. Sampling is exactly what let the fragment
    index die twice, and the books collection does not get to inherit that."""
    zeroed, inspected = BookVectorRepository().zero_dense()
    assert inspected > 0, "the books collection is empty — run the backfill"
    assert zeroed == 0, f"{zeroed} of {inspected} book vectors have zero norm"
