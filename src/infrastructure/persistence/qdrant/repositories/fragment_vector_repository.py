"""Fragment vector persistence in Qdrant."""
from __future__ import annotations

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from infrastructure.embeddings.bge_m3 import point_id
from shared.contracts.progress import NullProgress, ProgressReporter


_UPSERT_BATCH = 32


class FragmentVectorRepository:
    """Fragment vector CRUD operations."""

    def __init__(self, progress: ProgressReporter | None = None) -> None:
        # Reports batch-level detail inside the stage its caller opened.
        self.progress = progress or NullProgress()

    def upsert_fragments(self, fragments: list[dict]) -> int:
        """Upsert fragment vectors. Returns number of points upserted."""
        if not fragments:
            return 0

        # Delete existing fragments for these books first
        book_ids = {f["book_id"] for f in fragments}
        for book_id in book_ids:
            self.delete_for_book(book_id)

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
                            "confidence": fragment["confidence"],
                            "year": fragment["year"],
                            "window_index": window_index,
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
                collection_name=settings().fragments_collection,
                points=pontos[start:start + _UPSERT_BATCH],
                wait=True
            )

        return len(pontos)

    def delete_for_book(self, book_id: int) -> None:
        """Delete all vectors for a book."""
        qd = client()
        qd.delete(
            collection_name=settings().fragments_collection,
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

    def search_dense(
        self, 
        vector: list[float], 
        filters: dict | None = None, 
        limit: int = 10
    ) -> list[tuple[str, float]]:
        """Search using dense vector."""
        qd = client()
        
        # Convert filters to Qdrant format
        qdrant_filters = None
        if filters:
            must_conditions = []
            for key, value in filters.items():
                if isinstance(value, list):
                    must_conditions.append(
                        models.FieldCondition(
                            key=key, 
                            match=models.MatchAny(any=value)
                        )
                    )
                else:
                    must_conditions.append(
                        models.FieldCondition(
                            key=key, 
                            match=models.MatchValue(value=value)
                        )
                    )
            qdrant_filters = models.Filter(must=must_conditions)

        results = qd.search(
            collection_name=settings().fragments_collection,
            query_vector=models.NamedVector(
                name="dense",
                vector=vector
            ),
            filter=qdrant_filters,
            limit=limit,
        )

        return [
            (result.id, result.score) 
            for result in results
        ]

    def search_sparse(
        self, 
        vector: dict[int, float], 
        filters: dict | None = None, 
        limit: int = 10
    ) -> list[tuple[str, float]]:
        """Search using sparse vector."""
        qd = client()
        
        # Convert filters to Qdrant format
        qdrant_filters = None
        if filters:
            must_conditions = []
            for key, value in filters.items():
                if isinstance(value, list):
                    must_conditions.append(
                        models.FieldCondition(
                            key=key, 
                            match=models.MatchAny(any=value)
                        )
                    )
                else:
                    must_conditions.append(
                        models.FieldCondition(
                            key=key, 
                            match=models.MatchValue(value=value)
                        )
                    )
            qdrant_filters = models.Filter(must=must_conditions)

        results = qd.search(
            collection_name=settings().fragments_collection,
            query_vector=models.NamedSparseVector(
                name="sparse",
                vector=models.SparseVector(
                    indices=list(vector.keys()),
                    values=list(vector.values())
                )
            ),
            filter=qdrant_filters,
            limit=limit,
        )

        return [
            (result.id, result.score) 
            for result in results
        ]
