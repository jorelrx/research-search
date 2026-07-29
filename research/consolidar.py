"""assercao[] → nós Entidade + arestas MENCIONA/RELACIONA no Neo4j.

Puramente derivado do que já está em Postgres: não chama LLM, pode rodar de novo
a qualquer momento (mudou model_tier ou a fórmula) sem gastar um token.
"""
from __future__ import annotations

from application.knowledge.consolidate import Consolidate
from infrastructure.persistence.neo4j.repositories.knowledge_graph_repository import (
    KnowledgeGraphRepository,
)
from infrastructure.persistence.postgres.repositories.assertion_repository import (
    AssertionRepository,
)


def consolidar(livro_ids: list[int]) -> dict:
    consolidate = Consolidate(AssertionRepository(), KnowledgeGraphRepository())
    return consolidate(livro_ids)
