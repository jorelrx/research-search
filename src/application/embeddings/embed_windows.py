"""Use case: encode windows for vector storage."""
from __future__ import annotations

from dataclasses import dataclass

from domain.embeddings.ports import EmbeddingModel
from shared.types import DenseVector, SparseVector


@dataclass
class EmbedWindows:
    model: EmbeddingModel

    def __call__(self, texts: list[str]) -> tuple[list[DenseVector], list[SparseVector]]:
        """Encode a batch of texts. Returns (dense_vectors, sparse_vectors)."""
        if not texts:
            return [], []
        return self.model.encode_documents(texts)
