"""What the outside world must provide for the echo graph to exist."""
from __future__ import annotations

from typing import Protocol

from .echo import Echo, WindowHit


class EchoSource(Protocol):
    """Where window-level neighbours come from (the vector index)."""

    def hits_for_book(self, book_id: int, k: int, min_score: float,
                      min_words: int) -> list[WindowHit]: ...


class GraphWriter(Protocol):
    """Writes the derived graph. Deterministic, no LLM."""

    def upsert_structure(self, book: dict, fragments: list[dict]) -> None: ...

    def replace_echoes(self, book_id: int, echoes: list[Echo]) -> int:
        """Replaces this book's side of its edges; the other side is kept."""
        ...

    def delete_for_book(self, book_id: int) -> None: ...


class EchoReader(Protocol):
    def for_book(self, book_id: int, limit: int) -> list[Echo]: ...

    def pairs_for_book(self, book_id: int, min_score: float) -> list[Echo]:
        """Every edge of the book with `score >= min_score`, no limit."""
        ...


class MindSource(Protocol):
    def snapshot(self) -> dict:
        """The annotation tables as lists of dicts with stable keys, sorted:
        `concepts`, `concept_links`, `authors`, `wrote`, `claims`,
        `discusses`, `about`, `relations`. `spoken_by` is derived from
        `claims` and `wrote` by the use case (`domain.thoughts.mind`)."""
        ...


class MindWriter(Protocol):
    def replace_mind(self, snapshot: dict) -> dict:
        """Replaces the version's Concept, Claim and Author nodes (and their
        edges) with the snapshot; structure and ECHOES are kept. Returns
        counts."""
        ...
