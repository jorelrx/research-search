"""E1 — busca densa. Resolve paráfrase: 'agir sem se abalar' acha 'apatheia'.

Não conhece nenhuma outra estratégia. Devolve Resultado[] e pronto.
"""
from __future__ import annotations

from comum import config
from comum.modelos import Filtros, Resultado
from comum.qdrant import cliente
from ..preparar import Consulta, filtro_qdrant

NOME = "densa"


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    achados = cliente().query_points(
        collection_name=config.COLECAO_FRAGMENTOS,
        query=consulta.denso,
        using="denso",
        query_filter=filtro_qdrant(filtros),
        limit=limite,
        with_payload=True,
    ).points
    return [
        Resultado(livro_id=p.payload["livro_id"], caminho=p.payload["caminho"],
                  score=float(p.score), estrategia=NOME)
        for p in achados
    ]
