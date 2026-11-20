"""Vector store interfaces. Read and write are different types on purpose."""
from __future__ import annotations

from typing import Protocol


class VectorInventory(Protocol):
    """What is already stored for a book: fragment path -> windows written."""

    def existing_windows(self, book_id: int) -> dict[str, int]: ...

    def matching_windows(self, book_id: int,
                         fingerprints: dict[str, str]) -> dict[str, int]:
        """Counts only complete, contiguous windows with the expected identity."""
        ...


class VectorWriter(Protocol):
    def upsert_fragments(self, fragments: list[dict]) -> int: ...

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None: ...

    def delete_for_book(self, book_id: int) -> None: ...


class BookVectorWriter(Protocol):
    """One point per book, holding its catalogue entry as a vector.

    Separate from `VectorWriter` because that one speaks in fragments and
    windows; this one has neither. A book is a single point with no slicing
    and no resume story — rewriting it costs one forward pass.
    """

    def upsert_book(self, book_id: int, dense: list[float],
                    sparse: dict[int, float], payload: dict) -> None: ...

    def delete_book(self, book_id: int) -> None: ...

    def stored_ids(self) -> set[int]: ...
