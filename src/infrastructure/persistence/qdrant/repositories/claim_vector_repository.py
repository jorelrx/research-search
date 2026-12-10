"""Claim vectors: one dense point per claim, keyed by the claim id (spec 6.3, B2).

The text embedded is the claim's `text_pt`; the payload is where it sits
(`book_id`, `path`), so a hit names the fragment the claim was read from.
Dense only: a claim is one sentence, and the `claim` path is about sense, not
vocabulary. Written only by `SyncClaimVectors`; read by `ClaimStrategy`.
"""
from __future__ import annotations

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from shared.exceptions import ZeroDenseVector

_SCROLL_PAGE = 1000
_UPSERT_BATCH = 256


def create_claims_collection(name: str) -> bool:
    """Creates the collection when missing; True if it did."""
    qd = client()
    if qd.collection_exists(name):
        return False
    qd.create_collection(
        collection_name=name,
        vectors_config={"dense": models.VectorParams(
            size=settings().dense_dim, distance=models.Distance.COSINE)})
    qd.create_payload_index(name, "book_id", field_schema=models.PayloadSchemaType.INTEGER)
    return True


class ClaimVectorRepository:
    """Implements domain.retrieval.ports.ClaimIndex."""

    def __init__(self, collection: str | None = None) -> None:
        """`collection` overrides the configured one (a test's own collection)."""
        self._collection = collection

    @property
    def collection(self) -> str:
        return self._collection or settings().claims_collection

    def ensure(self) -> None:
        create_claims_collection(self.collection)

    def ids(self) -> set[int]:
        found: set[int] = set()
        offset = None
        while True:
            points, offset = client().scroll(
                collection_name=self.collection, limit=_SCROLL_PAGE, offset=offset,
                with_payload=False, with_vectors=False)
            found.update(int(p.id) for p in points)
            if offset is None:
                return found

    def upsert(self, points: list[tuple[int, int, str, list[float]]]) -> None:
        for claim_id, _book_id, path, dense in points:
            if not any(dense):
                raise ZeroDenseVector(
                    f"claim {claim_id} ({path}): a dense vector of zero norm. "
                    "Refusing to write it.")
        for start in range(0, len(points), _UPSERT_BATCH):
            client().upsert(
                collection_name=self.collection, wait=True,
                points=[models.PointStruct(
                    id=claim_id, vector={"dense": list(dense)},
                    payload={"book_id": book_id, "path": path})
                    for claim_id, book_id, path, dense
                    in points[start:start + _UPSERT_BATCH]])

    def delete(self, ids: list[int]) -> None:
        for start in range(0, len(ids), _SCROLL_PAGE):
            client().delete(
                collection_name=self.collection, wait=True,
                points_selector=models.PointIdsList(points=list(ids[start:start + _SCROLL_PAGE])))

    def nearest(self, dense: list[float], limit: int,
                book_ids: list[int] | None) -> list[tuple[int, str, float]]:
        query_filter = (models.Filter(must=[models.FieldCondition(
            key="book_id", match=models.MatchAny(any=list(book_ids)))])
            if book_ids else None)
        found = client().query_points(
            collection_name=self.collection, query=list(dense), using="dense",
            query_filter=query_filter, limit=limit, with_payload=True,
            timeout=max(1, settings().strategy_timeout)).points
        return [(int(p.payload["book_id"]), p.payload["path"], float(p.score))
                for p in found]

