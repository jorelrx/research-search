"""Fragmento[] → BGE-M3 → coleção `fragmentos` do Qdrant."""
from __future__ import annotations

from qdrant_client import models

from comum import config
from infrastructure.embeddings.bge_m3 import encode_documents, point_id
from comum.modelos import Fragmento
from comum.qdrant import cliente

from .fragmentar import trechos_de

LOTE = 32


def _payload(fragmento: Fragmento) -> dict:
    return {
        "livro_id": fragmento.livro_id,
        "caminho": fragmento.caminho,
        "obra_chave": fragmento.obra_chave,
        "trilha": fragmento.trilha,
        "idioma": fragmento.idioma,
        "autores": fragmento.autores,
        "papel": fragmento.papel,
        "voz": fragmento.voz,
        "tipo": fragmento.tipo,
        "ordem_global": fragmento.ordem_global,
        "confianca": fragmento.confianca,
        "ano": fragmento.ano,
    }


def gravar(fragmentos: list[Fragmento]) -> int:
    """Codifica os trechos dos fragmentos indexáveis. Devolve quantos pontos foram enviados.

    Um fragmento vira N pontos, um por trecho, todos com a chave do fragmento
    PAI no payload — a busca recupera trechos mas devolve fragmentos, e nada em
    `search/` depois da fusão precisa saber que trecho existe.

    Apaga os pontos do livro antes de inserir. A relação é 1:N e o número de
    trechos pode cair entre duas ingestões (o parâmetro mudou, ou o texto foi
    reparseado). Sem a limpeza, os pontos de índice alto sobreviveriam órfãos:
    vetores de texto que não existe mais, ainda competindo no ranking.
    """
    for livro_id in {f.livro_id for f in fragmentos}:
        remover(livro_id)

    indexaveis = [f for f in fragmentos if f.indexavel]
    if not indexaveis:
        return 0

    unidades = [
        (fragmento, indice, f"{fragmento.trilha}\n\n{trecho}")
        for fragmento in indexaveis
        for indice, trecho in enumerate(trechos_de(fragmento.texto))
    ]

    qd = cliente()
    enviados = 0
    for inicio in range(0, len(unidades), LOTE):
        lote = unidades[inicio:inicio + LOTE]
        densos, esparsos = encode_documents([texto for _, _, texto in lote])
        pontos = [
            models.PointStruct(
                id=ponto_id(f"{fragmento.chave}#{indice}"),
                vector={
                    "denso": denso,
                    "esparso": models.SparseVector(
                        indices=list(esparso.keys()), values=list(esparso.values())
                    ),
                },
                payload={**_payload(fragmento), "trecho_indice": indice},
            )
            for (fragmento, indice, _), denso, esparso in zip(lote, densos, esparsos)
        ]
        qd.upsert(collection_name=config.COLECAO_FRAGMENTOS, points=pontos, wait=True)
        enviados += len(pontos)
        print(f"  vetores: {enviados}/{len(unidades)}")
    return enviados


def remover(livro_id: int) -> None:
    cliente().delete(
        collection_name=config.COLECAO_FRAGMENTOS,
        points_selector=models.FilterSelector(
            filter=models.Filter(must=[
                models.FieldCondition(key="livro_id", match=models.MatchValue(value=livro_id))
            ])
        ),
        wait=True,
    )
