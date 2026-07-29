"""Use case: resolve a mention to a canonical entity key.

Shared between the free extraction path (Layer 2) and LLM enrichment.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.embeddings.ports import EmbeddingModel
from domain.knowledge.entity import Entity
from domain.knowledge.ports import EntityIndex
from shared.utils.text import slug


@dataclass
class ResolveEntity:
    embedding_model: EmbeddingModel
    entity_index: EntityIndex

    def __call__(self, name: str, type: str, cache: dict[str, str],
                 names_by_key: dict[str, str]) -> str:
        """Normalisation -> dense similarity (>0.92, same type) -> new entity.

        The `type` of an entity seen for the first time only as a relation
        endpoint (no mention of its own in the same group/window) ends up
        approximate — an accepted limitation.

        `names_by_key` (key -> canonical name) is updated on every key
        created/reused — whoever builds a prompt/context uses this to inject
        readable names instead of the internal normalised keys.
        """
        normalised = slug(name)
        if not normalised:
            return ""
        if normalised in cache:
            key = cache[normalised]
            names_by_key.setdefault(key, name)
            return key

        dense, _ = self.embedding_model.encode_query(name)
        found = self.entity_index.find_similar(dense, type)
        if found is not None:
            cache[normalised] = found.key
            names_by_key[found.key] = found.canonical_name or name
            return found.key

        key = f"entidade:{normalised}"
        self.entity_index.save(Entity(key=key, canonical_name=name, type=type), dense)
        cache[normalised] = key
        names_by_key[key] = name
        return key
