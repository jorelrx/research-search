"""Fragment vector persistence in Qdrant."""
from __future__ import annotations

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from infrastructure.embeddings.bge_m3 import point_id
from shared.contracts.progress import NullProgress, ProgressReporter


_UPSERT_BATCH = 32
_SCROLL_PAGE = 256


class FragmentVectorRepository:
    """Fragment vector CRUD operations."""

    def __init__(self, progress: ProgressReporter | None = None,
                 collection: str | None = None) -> None:
        # Reports batch-level detail inside the stage its caller opened.
        self.progress = progress or NullProgress()
        # `collection` overrides the configured one — the same escape hatch
        # DenseStrategy has, so a test can work on a throwaway index.
        self._collection = collection

    @property
    def collection(self) -> str:
        return self._collection or settings().fragments_collection

    def zero_dense(self, book_id: int | None = None,
                   limit: int | None = None) -> tuple[int, int]:
        """(points whose dense vector has zero norm, points inspected).

        The one check nothing else in the system can make. A zeroed vector
        keeps its point, its payload and its place in every count; cosine
        against it is a low score, never an error. Reading the vectors is the
        only way to see it, which is why `limit` exists: `GET /books` samples,
        a repair verifies in full. No `book_id` reads the whole collection.
        """
        book = None if book_id is None else models.Filter(must=[
            models.FieldCondition(key="book_id",
                                  match=models.MatchValue(value=book_id))
        ])
        zeroed = inspected = 0
        offset = None
        while True:
            page = _SCROLL_PAGE if limit is None else min(_SCROLL_PAGE, limit - inspected)
            points, offset = client().scroll(
                collection_name=self.collection,
                scroll_filter=book,
                limit=page,
                offset=offset,
                with_payload=False,
                with_vectors=["dense"],
            )
            for point in points:
                vector = point.vector.get("dense") if isinstance(point.vector, dict) else None
                inspected += 1
                if not vector or not any(vector):
                    zeroed += 1
            if offset is None or (limit is not None and inspected >= limit):
                return zeroed, inspected

    def upsert_fragments(self, fragments: list[dict]) -> int:
        """Upsert fragment vectors. Returns number of points upserted."""
        if not fragments:
            return 0

        # No wipe here on purpose: it made resuming impossible, since every
        # upsert destroyed exactly the windows a resume is trying to keep.
        # `StoreVectors` decides what to delete — the whole book when it has no
        # inventory, the stale paths when it has one.

        qd = client()
        pontos = []
        
        for fragment in fragments:
            for window_index, window_text in enumerate(fragment["windows"]):
                point_id_value = point_id(f"{fragment['key']}#{window_index}")
                
                # Convert sparse vector format
                sparse_indices = list(fragment["sparse_vectors"][window_index].keys())
                sparse_values = list(fragment["sparse_vectors"][window_index].values())
                
                pontos.append(
                    models.PointStruct(
                        id=point_id_value,
                        vector={
                            "dense": fragment["dense_vectors"][window_index],
                            "sparse": models.SparseVector(
                                indices=sparse_indices, 
                                values=sparse_values
                            ),
                        },
                        payload={
                            "book_id": fragment["book_id"],
                            "path": fragment["path"],
                            "work_key": fragment["work_key"],
                            "breadcrumb": fragment["breadcrumb"],
                            "language": fragment["language"],
                            "authors": fragment["authors"],
                            "role": fragment["role"],
                            "voice": fragment["voice"],
                            "type": fragment["type"],
                            "global_order": fragment["global_order"],
                            "year": fragment["year"],
                            "window_index": window_index,
                            "fingerprint": fragment.get("fingerprint"),
                        },
                    )
                )

        # Sent in batches: one request with every point can exceed Qdrant's
        # request-size limit for a book with many/long windows.
        batches = (len(pontos) + _UPSERT_BATCH - 1) // _UPSERT_BATCH
        for number, start in enumerate(range(0, len(pontos), _UPSERT_BATCH), start=1):
            self.progress.detail(
                f"uploading batch {number}/{batches} to Qdrant "
                f"({min(start + _UPSERT_BATCH, len(pontos))}/{len(pontos)} points)")
            qd.upsert(
                collection_name=self.collection,
                points=pontos[start:start + _UPSERT_BATCH],
                wait=True
            )

        return len(pontos)

    def delete_for_book(self, book_id: int) -> None:
        """Delete all vectors for a book."""
        qd = client()
        qd.delete(
            collection_name=self.collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(must=[
                    models.FieldCondition(
                        key="book_id",
                        match=models.MatchValue(value=book_id)
                    )
                ])
            ),
            wait=True,
        )

    def existing_windows(self, book_id: int) -> dict[str, int]:
        """Fragment path -> how many of its windows are already stored.

        Payload only, no vectors: this runs before a resumable stage 4, and
        the vectors are exactly what the resume exists to avoid moving.
        """
        qd = client()
        counts: dict[str, int] = {}
        offset = None
        while True:
            points, offset = qd.scroll(
                collection_name=self.collection,
                scroll_filter=models.Filter(must=[
                    models.FieldCondition(
                        key="book_id",
                        match=models.MatchValue(value=book_id)
                    )
                ]),
                limit=_SCROLL_PAGE,
                offset=offset,
                with_payload=["path"],
                with_vectors=False,
            )
            for point in points:
                path = point.payload["path"]
                counts[path] = counts.get(path, 0) + 1
            if offset is None:
                return counts

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None:
        """Delete actual point ids, including incomplete generations.

        Filter the scroll by book and select paths in Python: existing
        collections do not need a new payload index on `path`.
        """
        if not windows:
            return
        qd = client()
        offset = None
        while True:
            points, offset = qd.scroll(
                collection_name=self.collection,
                scroll_filter=models.Filter(must=[models.FieldCondition(
                    key="book_id", match=models.MatchValue(value=book_id))]),
                limit=_SCROLL_PAGE, offset=offset,
                with_payload=["path"], with_vectors=False)
            ids = [point.id for point in points if point.payload["path"] in windows]
            if ids:
                qd.delete(collection_name=self.collection,
                          points_selector=models.PointIdsList(points=ids), wait=True)
            if offset is None:
                return

    def matching_windows(self, book_id: int,
                         fingerprints: dict[str, str]) -> dict[str, int]:
        """Legacy or mixed generations must be encoded again, never guessed valid."""
        indices: dict[str, set[int]] = {}
        invalid: set[str] = set()
        offset = None
        while True:
            points, offset = client().scroll(
                collection_name=self.collection,
                scroll_filter=models.Filter(must=[models.FieldCondition(
                    key="book_id", match=models.MatchValue(value=book_id))]),
                limit=_SCROLL_PAGE, offset=offset,
                with_payload=["path", "window_index", "fingerprint"],
                with_vectors=False)
            for point in points:
                payload = point.payload
                path = payload["path"]
                index = payload.get("window_index")
                if (path not in fingerprints
                        or payload.get("fingerprint") != fingerprints[path]
                        or type(index) is not int or index < 0):
                    invalid.add(path)
                    continue
                seen = indices.setdefault(path, set())
                if index in seen:
                    invalid.add(path)
                seen.add(index)
            if offset is None:
                return {path: len(seen) for path, seen in indices.items()
                        if path not in invalid and seen == set(range(len(seen)))}
