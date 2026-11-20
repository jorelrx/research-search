"""Window neighbours from the vector index, for the derived echo graph.

The one thing worth saying about this file: it never encodes anything. The
vector it searches with is the one already sitting in the collection, reached
by point id. Building the whole echo graph of the acervo costs index queries
and no GPU at all.
"""
from __future__ import annotations

from qdrant_client import models

from domain.thoughts.echo import WindowHit
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import point_id
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from shared.contracts.progress import NullProgress, ProgressReporter


class QdrantEchoSource:
    """Implements `domain.thoughts.ports.EchoSource`."""

    def __init__(self, collection: str | None = None,
                 progress: ProgressReporter | None = None) -> None:
        self._collection = collection
        self.progress = progress or NullProgress()

    @property
    def collection(self) -> str:
        return self._collection or settings().fragments_collection

    def hits_for_book(self, book_id: int, k: int, min_score: float,
                      min_words: int) -> list[WindowHit]:
        """Every cross-book neighbour of every window this book has stored.

        `min_words` is applied by the caller's fragment list, not here — the
        index payload carries no word count. It stays in the signature because
        the port declares it and a future payload change could serve it.
        """
        vectors = FragmentVectorRepository(collection=self._collection)
        windows = vectors.existing_windows(book_id)
        other_books = models.Filter(must_not=[
            models.FieldCondition(key="book_id",
                                  match=models.MatchValue(value=book_id))
        ])
        hits: list[WindowHit] = []
        total = sum(windows.values())
        self.progress.set_total(total)
        for path, count in sorted(windows.items()):
            src_key = f"{book_id}:{path}"
            for index in range(count):
                self.progress.detail(f"{src_key}#{index}")
                found = client().query_points(
                    collection_name=self.collection,
                    query=point_id(f"{src_key}#{index}"),
                    using="dense",
                    query_filter=other_books,
                    limit=k,
                    score_threshold=min_score or None,
                    with_payload=["book_id", "path"],
                ).points
                hits.extend(
                    WindowHit(
                        src_key=src_key,
                        dst_key=f"{point.payload['book_id']}:{point.payload['path']}",
                        score=float(point.score),
                    )
                    for point in found
                )
                self.progress.advance()
        return hits
