"""Use case: store fragment vectors in Qdrant."""
from __future__ import annotations

from dataclasses import dataclass

from domain.chunking.fragment import Fragment
from domain.embeddings.ports import EmbeddingModel
from domain.vector_store.ports import VectorWriter


@dataclass
class StoreVectors:
    vector_writer: VectorWriter
    embedding_model: EmbeddingModel

    def __call__(self, fragments: list[Fragment]) -> int:
        """Encode fragment windows and store vectors. Returns number of points stored."""
        if not fragments:
            return 0

        # Prepare data for vector storage
        indexable_fragments = [f for f in fragments if f.indexable]
        if not indexable_fragments:
            return 0

        # Create windows and encode them
        from application.chunking.slice_windows import SliceWindows, window_policy_from_settings
        
        slicer = SliceWindows(window_policy_from_settings())

        prepared_fragments = []
        
        for fragment in indexable_fragments:
            windows = slicer(fragment.text)
            if not windows:
                continue

            # Encode windows
            window_texts = [window.text for window in windows]
            dense_vectors, sparse_vectors = self.embedding_model.encode_documents(window_texts)

            prepared_fragments.append({
                "book_id": fragment.book_id,
                "key": fragment.key,
                "path": fragment.path,
                "work_key": fragment.work_key,
                "breadcrumb": fragment.breadcrumb,
                "language": fragment.language,
                "authors": fragment.authors,
                "role": fragment.role,
                "voice": fragment.voice,
                "type": fragment.type,
                "global_order": fragment.global_order,
                "confidence": fragment.confidence,
                "year": fragment.year,
                "windows": window_texts,
                "dense_vectors": dense_vectors,
                "sparse_vectors": sparse_vectors,
            })

        # Store vectors
        return self.vector_writer.upsert_fragments(prepared_fragments)
