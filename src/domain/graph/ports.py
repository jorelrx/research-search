"""What the outside world must provide for the structural graph to exist."""
from __future__ import annotations

from typing import Protocol

from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure


class GraphWriter(Protocol):
    """Writes the structural graph (Layer 1: deterministic, no LLM)."""

    def store_structure(self, book: BookStructure, fragments: list[Fragment]) -> None: ...

    def delete_for_book(self, book_id: int) -> None: ...


class GraphReader(Protocol):
    """Reads the graph for retrieval. Populated starting with knowledge extraction."""

    def neighbours_by_entity(self, entity_key: str, radius: int = 1) -> list[str]: ...

    def fragments_for_entity(self, entity_key: str, limit: int = 20) -> list[str]: ...
