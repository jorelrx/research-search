"""Vector store interfaces."""
from __future__ import annotations

from typing import Protocol

from shared.types import DenseVector, SparseVector


class VectorWriter(Protocol):
    """Write vectors to the vector store."""

    def upsert_points(self, collection: str, points: list[dict]) -> int: ...

    def delete_for_book(self, collection: str, book_id: int) -> None: ...


class VectorReader(Protocol):
    """Read vectors from the vector store."""

    def search_dense(
        self, 
        collection: str, 
        vector: DenseVector, 
        filters: dict | None = None, 
        limit: int = 10
    ) -> list[tuple[str, float]]: ...

    def search_sparse(
        self, 
        collection: str, 
        vector: SparseVector, 
        filters: dict | None = None, 
        limit: int = 10
    ) -> list[tuple[str, float]]: ...
