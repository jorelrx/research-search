"""Embedding model interface."""
from __future__ import annotations

from typing import Protocol

from shared.types import DenseVector, SparseVector


class EmbeddingModel(Protocol):
    """Encode text into dense and sparse vectors."""

    def encode_documents(self, texts: list[str]) -> tuple[list[DenseVector], list[SparseVector]]: ...

    def encode_query(self, text: str) -> tuple[DenseVector, SparseVector]: ...
