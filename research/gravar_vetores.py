"""Fragmento[] → BGE-M3 → coleção `fragmentos` do Qdrant."""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.bge import codificar_documentos, ponto_id
from comum.modelos import Fragmento
from comum.qdrant import cliente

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
    """Codifica e envia só os indexáveis. Devolve quantos foram enviados."""
    indexaveis = [f for f in fragmentos if f.indexavel]
    if not indexaveis:
        return 0

    qd = cliente()
    enviados = 0
    for inicio in range(0, len(indexaveis), LOTE):
        lote = indexaveis[inicio:inicio + LOTE]
        densos, esparsos = codificar_documentos([f.texto_indexado for f in lote])
        pontos = [
            models.PointStruct(
                id=ponto_id(fragmento.chave),
                vector={
                    "denso": denso,
                    "esparso": models.SparseVector(
                        indices=list(esparso.keys()), values=list(esparso.values())
                    ),
                },
                payload=_payload(fragmento),
            )
            for fragmento, denso, esparso in zip(lote, densos, esparsos)
        ]
        qd.upsert(collection_name=config.COLECAO_FRAGMENTOS, points=pontos, wait=True)
        enviados += len(pontos)
        print(f"  vetores: {enviados}/{len(indexaveis)}")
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
