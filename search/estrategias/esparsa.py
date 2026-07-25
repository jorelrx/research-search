"""E2 — busca esparsa (pesos lexicais aprendidos do BGE-M3).

Resolve termo raro, nome próprio e grafia de época ('elle', 'sciencia'),
onde o vetor denso treinado em língua moderna erra.
"""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.modelos import Filtros, Resultado
from comum.qdrant import cliente
from ..preparar import Consulta, filtro_qdrant

NOME = "esparsa"


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    if not consulta.esparso:
        return []
    vetor = models.SparseVector(
        indices=list(consulta.esparso.keys()),
        values=list(consulta.esparso.values()),
    )
    achados = cliente().query_points(
        collection_name=config.COLECAO_FRAGMENTOS,
        query=vetor,
        using="esparso",
        query_filter=filtro_qdrant(filtros),
        limit=limite,
        with_payload=True,
    ).points
    return [
        Resultado(livro_id=p.payload["livro_id"], caminho=p.payload["caminho"],
                  score=float(p.score), estrategia=NOME)
        for p in achados
    ]
