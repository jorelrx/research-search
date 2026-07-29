"""Resolução de entidade — compartilhada entre a extração grátis (Tarefa 4) e o
enriquecimento por LLM (`research/enriquecer.py`).

Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade. A regra
não muda conforme quem gerou a menção — a coleção Qdrant `entidades` é o
dicionário canônico do acervo inteiro, e as duas vias escrevem/leem dele.
"""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.texto import slug
from infrastructure.embeddings.bge_m3 import encode_query as codificar_pergunta, point_id
from infrastructure.persistence.qdrant.client import client as cliente

_LIMIAR_SIMILARIDADE = 0.92


def resolver_entidade(nome: str, tipo: str, cache: dict[str, str],
                       nomes_por_chave: dict[str, str]) -> str:
    """Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade.

    `tipo` de uma entidade vista pela primeira vez só como ponta de relação
    (sem menção própria no mesmo grupo/janela) fica aproximado — limitação
    aceita, ver spec mestre §8 e sub-spec §9.

    `nomes_por_chave` (chave → nome canônico) é atualizado a cada chave
    criada/reutilizada — quem monta prompt/contexto usa isto para injetar
    nomes legíveis em vez das chaves internas normalizadas.
    """
    normalizado = slug(nome)
    if not normalizado:
        return ""
    if normalizado in cache:
        chave = cache[normalizado]
        nomes_por_chave.setdefault(chave, nome)
        return chave

    denso, _ = codificar_pergunta(nome)
    achados = cliente().query_points(
        collection_name=config.COLECAO_ENTIDADES, query=denso, using="denso",
        query_filter=models.Filter(must=[
            models.FieldCondition(key="tipo", match=models.MatchValue(value=tipo))
        ]),
        limit=1, with_payload=True,
    ).points
    if achados and achados[0].score > _LIMIAR_SIMILARIDADE:
        chave = achados[0].payload["chave"]
        cache[normalizado] = chave
        nomes_por_chave[chave] = achados[0].payload.get("nome_canonico", nome)
        return chave

    chave = f"entidade:{normalizado}"
    cliente().upsert(
        collection_name=config.COLECAO_ENTIDADES,
        points=[models.PointStruct(
            id=ponto_id(chave), vector={"denso": denso},
            payload={"chave": chave, "nome_canonico": nome, "tipo": tipo},
        )],
        wait=True,
    )
    cache[normalizado] = chave
    nomes_por_chave[chave] = nome
    return chave
