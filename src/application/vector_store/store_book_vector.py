"""Use case: one catalogue vector per book.

Reads metadata from Postgres rather than taking it as an argument. That is
what lets ingestion, reindex and backfill share one code path: by the time
this runs, stage 3 has already written the book and its authors, so Postgres
is the source of truth for all three callers and none of them touches the
network.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.book_embedding_input import book_embedding_text
from domain.documents.ports import BookMetadataReader
from domain.embeddings.ports import EmbeddingModel
from domain.vector_store.ports import BookVectorWriter

from .store_vectors import _reject_zero_vectors


@dataclass
class StoreBookVector:
    metadata: BookMetadataReader
    vectors: BookVectorWriter
    embedding_model: EmbeddingModel

    def __call__(self, book_id: int) -> bool:
        """Encode and write one book. False when there is no metadata row.

        False rather than an exception: reindex and backfill both iterate, and
        a book that vanished between listing and encoding is a race, not a
        fault.
        """
        entry = self.metadata.metadata_for(book_id)
        if entry is None:
            return False

        text = book_embedding_text(entry.title, entry.subtitle,
                                   entry.authors, entry.subjects)
        dense_vectors, sparse_vectors = self.embedding_model.encode_documents([text])
        # Same guard the fragment path applies, for the same reason: stored, a
        # zeroed vector reads as a low score and never as a fault.
        _reject_zero_vectors(f"book {book_id}", dense_vectors)

        self.vectors.upsert_book(
            book_id=book_id,
            dense=dense_vectors[0],
            sparse=sparse_vectors[0],
            payload={
                "book_id": book_id,
                "title": entry.title,
                "subtitle": entry.subtitle,
                "authors": entry.authors,
                "subjects": entry.subjects,
                # Singular, matching the payload index and `Filters.language`.
                # A book with several languages is indexed under the first.
                "language": entry.languages[0] if entry.languages else "",
                "languages": entry.languages,
            },
        )
        return True

    def missing(self) -> list[int]:
        """Books in Postgres with no vector in Qdrant. Drives the backfill."""
        stored = self.vectors.stored_ids()
        return [book_id for book_id in self.metadata.all_ids()
                if book_id not in stored]
