"""Entity[] + Assertion[] (consolidated) -> Neo4j. The derived knowledge graph."""
from __future__ import annotations

from domain.knowledge.entity import Entity
from infrastructure.persistence.legacy_names import graph_label as L
from infrastructure.persistence.legacy_names import graph_property as P
from infrastructure.persistence.legacy_names import graph_relationship as R
from infrastructure.persistence.neo4j.driver import driver


class KnowledgeGraphRepository:
    """Implements domain.knowledge.ports.KnowledgeGraphWriter."""

    def store_entity(self, entity: Entity, weight: float, agreement: int,
                      max_tier: float, models: list[str]) -> None:
        with driver().session() as session:
            session.run(
                f"MERGE (e:{L('Entity')} {{{P('key')}: $key}}) "
                f"SET e.{P('canonical_name')}=$name, e.{P('type')}=$type, "
                f"    e.{P('aliases')}=$aliases, e.{P('weight')}=$weight, "
                f"    e.{P('agreement')}=$agreement, e.{P('max_tier')}=$max_tier, "
                f"    e.{P('models')}=$models",
                key=entity.key, name=entity.canonical_name, type=entity.type,
                aliases=entity.aliases, weight=weight, agreement=agreement,
                max_tier=max_tier, models=models,
            )

    def store_mention(self, fragment_key: str, entity_key: str, weight: float,
                       agreement: int, max_tier: float, models: list[str]) -> None:
        with driver().session() as session:
            session.run(
                f"MATCH (f:{L('Fragment')} {{{P('key')}: $f_key}}), "
                f"(e:{L('Entity')} {{{P('key')}: $e_key}}) "
                f"MERGE (f)-[m:{R('MENTIONS')}]->(e) "
                f"SET m.{P('weight')}=$weight, m.{P('agreement')}=$agreement, "
                f"    m.{P('max_tier')}=$max_tier, m.{P('models')}=$models",
                f_key=fragment_key, e_key=entity_key, weight=weight,
                agreement=agreement, max_tier=max_tier, models=models,
            )

    def store_relation(self, subject_key: str, predicate: str, object_key: str,
                        weight: float, agreement: int, max_tier: float,
                        models: list[str], origins: list[str]) -> None:
        with driver().session() as session:
            session.run(
                f"MATCH (s:{L('Entity')} {{{P('key')}: $subject}}), "
                f"(o:{L('Entity')} {{{P('key')}: $object}}) "
                f"MERGE (s)-[r:{R('RELATES')} {{{P('predicate')}: $predicate}}]->(o) "
                f"SET r.{P('weight')}=$weight, r.{P('agreement')}=$agreement, "
                f"    r.{P('max_tier')}=$max_tier, r.{P('models')}=$models, "
                f"    r.{P('origins')}=$origins",
                subject=subject_key, object=object_key, predicate=predicate,
                weight=weight, agreement=agreement, max_tier=max_tier,
                models=models, origins=origins,
            )
