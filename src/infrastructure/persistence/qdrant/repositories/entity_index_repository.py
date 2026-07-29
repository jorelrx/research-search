"""Entity dictionary persistence in Qdrant (`entities` collection).

Normalisation -> dense similarity (>0.92, same type) -> new entity. The rule
does not change depending on who generated the mention — this collection is
the canonical dictionary for the whole acervo, and both the free extraction
path and the LLM enrichment path read/write through it.
"""
from __future__ import annotations

from qdrant_client import models

from domain.knowledge.entity import Entity
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import point_id
from infrastructure.persistence.qdrant.client import client

_SIMILARITY_THRESHOLD = 0.92


class EntityIndexRepository:
    """Implements domain.knowledge.ports.EntityIndex."""

    def find_similar(self, vector: list[float], type: str) -> Entity | None:
        found = client().query_points(
            collection_name=settings().entities_collection, query=vector, using="dense",
            query_filter=models.Filter(must=[
                models.FieldCondition(key="type", match=models.MatchValue(value=type))
            ]),
            limit=1, with_payload=True,
        ).points
        if not found or found[0].score <= _SIMILARITY_THRESHOLD:
            return None
        payload = found[0].payload
        return Entity(key=payload["key"], canonical_name=payload["canonical_name"],
                       type=payload["type"], aliases=payload.get("aliases", []))

    def save(self, entity: Entity, vector: list[float]) -> None:
        client().upsert(
            collection_name=settings().entities_collection,
            points=[models.PointStruct(
                id=point_id(entity.key), vector={"dense": vector},
                payload={"key": entity.key, "canonical_name": entity.canonical_name,
                          "type": entity.type},
            )],
            wait=True,
        )
