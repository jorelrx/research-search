"""What the outside world must provide for knowledge extraction/enrichment."""
from __future__ import annotations

from typing import Protocol

from shared.types import DenseVector

from .assertion import Assertion
from .entity import Entity


class EntityIndex(Protocol):
    """The canonical entity dictionary (Qdrant `entities` collection).

    Both the free extraction path (Layer 2) and the LLM enrichment path read
    and write through the same index, so a mention resolves to the same
    entity regardless of who generated it.
    """

    def find_similar(self, vector: DenseVector, type: str) -> Entity | None: ...

    def save(self, entity: Entity, vector: DenseVector) -> None: ...


class AssertionRepository(Protocol):
    """Ledger of assertions: append-only, one row per vote from a model."""

    def start_pass(self, book_id: int, provider: str, model: str,
                    tier: float, tier_label: str) -> int: ...

    def register_batch(self, enrichment_id: int, batch: int,
                        start_path: str, end_path: str) -> None: ...

    def mark_batch(self, enrichment_id: int, batch: int, status: str,
                    error: str | None = None) -> None: ...

    def finish_pass(self, enrichment_id: int, batches_ok: int, batches_failed: int) -> None: ...

    def save(self, enrichment_id: int, book_id: int, batch: int,
              assertion: Assertion) -> None: ...

    def fragments_for_book(self, book_id: int) -> list[tuple[str, str, str]]:
        """(path, text, language) of every indexable fragment, in reading order."""
        ...

    def fragments_with_order(self, book_id: int) -> list[tuple[str, int, int, str]]:
        """(path, global_order, word_count, text) of every indexable fragment."""
        ...

    def affected_entities(self, book_ids: list[int]) -> set[str]: ...

    def mention_rows(self, entity_key: str) -> list[dict]: ...

    def relation_groups(self, book_ids: list[int]) -> dict[tuple[str, str, str], list[dict]]: ...


class KnowledgeGraphWriter(Protocol):
    """Writes the derived, consolidated knowledge graph (Neo4j)."""

    def store_entity(self, entity: Entity, weight: float, agreement: int,
                      max_tier: float, models: list[str]) -> None: ...

    def store_mention(self, fragment_key: str, entity_key: str, weight: float,
                       agreement: int, max_tier: float, models: list[str]) -> None: ...

    def store_relation(self, subject_key: str, predicate: str, object_key: str,
                        weight: float, agreement: int, max_tier: float,
                        models: list[str], origins: list[str]) -> None: ...
