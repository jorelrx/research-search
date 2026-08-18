"""Vector store interfaces. Read and write are different types on purpose."""
from __future__ import annotations

from typing import Protocol


class VectorInventory(Protocol):
    """What is already stored for a book: fragment path -> windows written."""

    def existing_windows(self, book_id: int) -> dict[str, int]: ...


class VectorWriter(Protocol):
    def upsert_fragments(self, fragments: list[dict]) -> int: ...

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None: ...

    def delete_for_book(self, book_id: int) -> None: ...
