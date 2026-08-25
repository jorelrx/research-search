"""Book-level vectors: one point per book, built from its catalogue entry.

This collection answers "which books are about X", which is a different
question from "which passage says X" and deliberately gets a different index.
It matches cataloguing, not content: a book that discusses stoicism at length
but is catalogued only as "Ethics" will not surface here. That trade was made
knowingly — see the spec's "Consequência aceita".
"""
from __future__ import annotations

from qdrant_client import models

from domain.retrieval.filters import Filters
from domain.retrieval.result import BookHit
from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client

_SCROLL_PAGE = 256


class BookVectorRepository:
    """Implements domain.vector_store.ports.BookVectorWriter."""

    def __init__(self, collection: str | None = None) -> None:
        self._collection = collection

    @property
    def collection(self) -> str:
        return self._collection or settings().books_collection

    def upsert_book(self, book_id: int, dense: list[float],
                    sparse: dict[int, float], payload: dict) -> None:
        client().upsert(
            collection_name=self.collection,
            points=[models.PointStruct(
                id=book_id,
                vector={
                    "dense": dense,
                    "sparse": models.SparseVector(
                        indices=list(sparse.keys()), values=list(sparse.values())),
                },
                payload=payload,
            )],
            wait=True,
        )

    def delete_book(self, book_id: int) -> None:
        client().delete(
            collection_name=self.collection,
            points_selector=models.PointIdsList(points=[book_id]),
            wait=True,
        )

    def stored_ids(self) -> set[int]:
        """Which books already have a vector. Drives the backfill."""
        ids: set[int] = set()
        offset = None
        while True:
            points, offset = client().scroll(
                collection_name=self.collection, limit=_SCROLL_PAGE,
                offset=offset, with_payload=False, with_vectors=False)
            ids.update(int(point.id) for point in points)
            if offset is None:
                return ids

    def search(self, dense: list[float], sparse: dict[int, float],
               filters: Filters, limit: int = 20) -> list[BookHit]:
        """Dense and sparse queried separately, best score per book kept.

        No RRF here: with one point per book the two rankings cover the same
        handful of items, and position-based fusion over a twenty-item list
        says less than the scores themselves do.
        """
        conditions = []
        if filters.language:
            conditions.append(models.FieldCondition(
                key="language", match=models.MatchValue(value=filters.language)))
        if filters.authors:
            conditions.append(models.FieldCondition(
                key="authors", match=models.MatchAny(any=filters.authors)))
        query_filter = models.Filter(must=conditions) if conditions else None

        best: dict[int, float] = {}
        for using, vector in (
            ("dense", dense),
            ("sparse", models.SparseVector(indices=list(sparse.keys()),
                                           values=list(sparse.values()))),
        ):
            if using == "sparse" and not sparse:
                continue
            found = client().query_points(
                collection_name=self.collection, query=vector, using=using,
                query_filter=query_filter, limit=limit, with_payload=False,
            ).points
            for point in found:
                book_id = int(point.id)
                score = float(point.score)
                if score > best.get(book_id, float("-inf")):
                    best[book_id] = score

        ranked = sorted(best.items(), key=lambda pair: pair[1], reverse=True)
        return [BookHit(book_id=book_id, score=score)
                for book_id, score in ranked[:limit]]

    def zero_dense(self, limit: int | None = None) -> tuple[int, int]:
        """(points with a zero-norm dense vector, points inspected).

        Same check `FragmentVectorRepository` makes, for the same reason: a
        zeroed vector keeps its point, its payload and every count, and scores
        low rather than failing. The new collection does not get to inherit the
        blind spot that killed the old one twice.
        """
        zeroed = inspected = 0
        offset = None
        while True:
            page = _SCROLL_PAGE if limit is None else min(_SCROLL_PAGE, limit - inspected)
            points, offset = client().scroll(
                collection_name=self.collection, limit=page, offset=offset,
                with_payload=False, with_vectors=["dense"])
            for point in points:
                vector = point.vector.get("dense") if isinstance(point.vector, dict) else None
                inspected += 1
                if not vector or not any(vector):
                    zeroed += 1
            if offset is None or (limit is not None and inspected >= limit):
                return zeroed, inspected
