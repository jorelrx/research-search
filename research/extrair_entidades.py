"""Fragmento → spaCy (grupos de sentenças) → GLiNER (entidade) → GLiREL
(relação) → assercao[]. Camada 2 grátis e obrigatória: roda sempre no
`ingerir`, sem chamar LLM.

Mesmo formato de asserção que o enriquecimento por LLM (mesma tabela
`assercao`, mesmo `consolidar` noisy-OR) — só muda quem gera o voto e como.
"""
from __future__ import annotations

import infrastructure.nlp.spacy_gliner_glirel as nlp
from application.knowledge.consolidate import Consolidate
from application.knowledge.extract_entities import ExtractEntities
from application.knowledge.resolve_entity import ResolveEntity
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.persistence.neo4j.repositories.knowledge_graph_repository import (
    KnowledgeGraphRepository,
)
from infrastructure.persistence.postgres.repositories.assertion_repository import (
    AssertionRepository,
)
from infrastructure.persistence.qdrant.repositories.entity_index_repository import (
    EntityIndexRepository,
)


def extrair(livro_id: int) -> dict:
    s = settings()
    tier, label = s.model_tier.get("local:gliner_glirel", s.default_tier)
    assertions = AssertionRepository()
    extract_entities = ExtractEntities(
        nlp=nlp,
        resolve_entity=ResolveEntity(BgeM3(), EntityIndexRepository()),
        assertions=assertions,
        consolidate=Consolidate(assertions, KnowledgeGraphRepository()),
        gliner_word_limit=s.gliner_word_limit,
        gliner_threshold=s.gliner_threshold,
        glirel_threshold=s.glirel_threshold,
        glirel_top_k=s.glirel_top_k,
        tier=tier,
        tier_label=label,
    )
    return extract_entities(livro_id)
