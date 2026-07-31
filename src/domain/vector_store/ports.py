"""Vector store interfaces."""
from __future__ import annotations

from typing import Protocol


class VectorWriter(Protocol):
    """Write vectors to the vector store."""

    def upsert_points(self, collection: str, points: list[dict]) -> int: ...

    def delete_for_book(self, collection: str, book_id: int) -> None: ...
