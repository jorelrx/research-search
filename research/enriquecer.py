"""Janelas de fragmentos → LLM → assercao[] (append-only). Sem retry, sem backoff.

Livro-razão, não cache: toda afirmação que o modelo faz fica gravada para sempre,
com a assinatura de quem a fez.
"""
from __future__ import annotations

from application.knowledge.consolidate import Consolidate
from application.knowledge.enrich import Enrich
from application.knowledge.resolve_entity import ResolveEntity
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.llm.openai_client import get_completion_model, model_tier
from infrastructure.persistence.neo4j.repositories.knowledge_graph_repository import (
    KnowledgeGraphRepository,
)
from infrastructure.persistence.postgres.repositories.assertion_repository import (
    AssertionRepository,
)
from infrastructure.persistence.qdrant.repositories.entity_index_repository import (
    EntityIndexRepository,
)


def enriquecer(livro_id: int) -> dict:
    s = settings()
    tier, label = model_tier()
    assertions = AssertionRepository()
    enrich = Enrich(
        completion_model=get_completion_model(),
        resolve_entity=ResolveEntity(BgeM3(), EntityIndexRepository()),
        assertions=assertions,
        consolidate=Consolidate(assertions, KnowledgeGraphRepository()),
        provider=s.llm_provider,
        model=s.llm_model,
        tier=tier,
        tier_label=label,
        token_budget=s.extraction_batch,
    )
    return enrich(livro_id)
