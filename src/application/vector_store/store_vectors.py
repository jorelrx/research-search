"""Use case: store fragment vectors in Qdrant."""
from __future__ import annotations

from dataclasses import dataclass, field

from application.chunking.slice_windows import SliceWindows
from domain.chunking.embedding_input import embedding_text
from domain.chunking.fragment import Fragment
from domain.embeddings.ports import EmbeddingModel
from domain.vector_store.ports import VectorWriter
from shared.contracts.progress import NullProgress, ProgressReporter


@dataclass
class StoreVectors:
    vector_writer: VectorWriter
    embedding_model: EmbeddingModel
    slicer: SliceWindows
    # Reports inside the stage its caller opened — never opens one itself.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, fragments: list[Fragment]) -> int:
        """Encode fragment windows and store vectors. Returns number of points stored."""
        if not fragments:
            return 0

        # Prepare data for vector storage
        indexable_fragments = [f for f in fragments if f.indexable]
        if not indexable_fragments:
            return 0

        # Only the encoding loop is measured. `upsert_fragments` below is a
        # single batched call, so the bar sits at 100% during the upload —
        # accepted, encoding dominates the stage.
        self.progress.set_total(len(indexable_fragments))
        prepared_fragments = []

        windows_total = 0
        for fragment in indexable_fragments:
            windows = self.slicer(fragment.text)
            if not windows:
                self.progress.advance()
                continue

            # Encode windows. Each one is prefixed with the fragment's
            # breadcrumb — after slicing, never before, or only window 0 would
            # carry it and the rest would embed as anonymous prose.
            window_texts = [embedding_text(fragment.breadcrumb, window.text)
                            for window in windows]
            windows_total += len(window_texts)
            self.progress.detail(
                f"encoding {fragment.path} · {len(window_texts)} window(s) · "
                f"{windows_total} encoded so far")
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
            self.progress.advance()

        # Store vectors. The repository reports its own batches from here on —
        # the bar is at 100% by now, and the upload is not instant.
        self.progress.detail(f"uploading {windows_total} points to Qdrant")
        return self.vector_writer.upsert_fragments(prepared_fragments)
