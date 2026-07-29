"""Entity[] + Assertion[] (consolidated) -> Neo4j. The derived knowledge graph."""
from __future__ import annotations

from domain.knowledge.entity import Entity
from infrastructure.persistence.neo4j.driver import driver


class KnowledgeGraphRepository:
    """Implements domain.knowledge.ports.KnowledgeGraphWriter."""

    def store_entity(self, entity: Entity, weight: float, agreement: int,
                      max_tier: float, models: list[str]) -> None:
        with driver().session() as session:
            session.run(
                f"MERGE (e:Entity {{key: $key}}) "
                f"SET e.canonical_name=$name, e.type=$type, "
                f"    e.aliases=$aliases, e.weight=$weight, "
                f"    e.agreement=$agreement, e.max_tier=$max_tier, "
                f"    e.models=$models",
                key=entity.key, name=entity.canonical_name, type=entity.type,
                aliases=entity.aliases, weight=weight, agreement=agreement,
                max_tier=max_tier, models=models,
            )

    def store_mention(self, fragment_key: str, entity_key: str, weight: float,
                       agreement: int, max_tier: float, models: list[str]) -> None:
        with driver().session() as session:
            session.run(
                f"MATCH (f:Fragment {{key: $f_key}}), "
                f"(e:Entity {{key: $e_key}}) "
                f"MERGE (f)-[m:MENTIONS]->(e) "
                f"SET m.weight=$weight, m.agreement=$agreement, "
                f"    m.max_tier=$max_tier, m.models=$models",
                f_key=fragment_key, e_key=entity_key, weight=weight,
                agreement=agreement, max_tier=max_tier, models=models,
            )

    def store_relation(self, subject_key: str, predicate: str, object_key: str,
                        weight: float, agreement: int, max_tier: float,
                        models: list[str], origins: list[str]) -> None:
        with driver().session() as session:
            session.run(
                f"MATCH (s:Entity {{key: $subject}}), "
                f"(o:Entity {{key: $object}}) "
                f"MERGE (s)-[r:RELATES {{predicate: $predicate}}]->(o) "
                f"SET r.weight=$weight, r.agreement=$agreement, "
                f"    r.max_tier=$max_tier, r.models=$models, "
                f"    r.origins=$origins",
                subject=subject_key, object=object_key, predicate=predicate,
                weight=weight, agreement=agreement, max_tier=max_tier,
                models=models, origins=origins,
            )
