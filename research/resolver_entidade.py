"""Resolução de entidade — compartilhada entre a extração grátis (Tarefa 4) e o
enriquecimento por LLM (`research/enriquecer.py`).

Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade. A regra
não muda conforme quem gerou a menção — a coleção Qdrant `entidades` é o
dicionário canônico do acervo inteiro, e as duas vias escrevem/leem dele.
"""
from __future__ import annotations

from application.knowledge.resolve_entity import ResolveEntity
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.persistence.qdrant.repositories.entity_index_repository import (
    EntityIndexRepository,
)

_resolve_entity = ResolveEntity(BgeM3(), EntityIndexRepository())


def resolver_entidade(nome: str, tipo: str, cache: dict[str, str],
                       nomes_por_chave: dict[str, str]) -> str:
    return _resolve_entity(nome, tipo, cache, nomes_por_chave)
