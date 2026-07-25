"""Criação idempotente das três coleções do Qdrant."""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.qdrant import cliente

_DENSO = models.VectorParams(size=config.DIMENSAO_DENSA, distance=models.Distance.COSINE)


def criar_colecoes() -> list[str]:
    """Cria o que faltar. Devolve os nomes criados nesta execução."""
    qd = cliente()
    existentes = {c.name for c in qd.get_collections().collections}
    criadas: list[str] = []

    if config.COLECAO_FRAGMENTOS not in existentes:
        qd.create_collection(
            collection_name=config.COLECAO_FRAGMENTOS,
            vectors_config={"denso": _DENSO},
            sparse_vectors_config={
                "esparso": models.SparseVectorParams(
                    modifier=models.Modifier.IDF
                )
            },
        )
        for campo, tipo in [
            ("livro_id", models.PayloadSchemaType.INTEGER),
            ("obra_chave", models.PayloadSchemaType.KEYWORD),
            ("autores", models.PayloadSchemaType.KEYWORD),
            ("idioma", models.PayloadSchemaType.KEYWORD),
            ("papel", models.PayloadSchemaType.KEYWORD),
            ("voz", models.PayloadSchemaType.KEYWORD),
        ]:
            qd.create_payload_index(config.COLECAO_FRAGMENTOS, campo, field_schema=tipo)
        criadas.append(config.COLECAO_FRAGMENTOS)

    for nome in (config.COLECAO_DIVISOES, config.COLECAO_ENTIDADES):
        if nome not in existentes:
            qd.create_collection(collection_name=nome, vectors_config={"denso": _DENSO})
            qd.create_payload_index(
                nome, "livro_id", field_schema=models.PayloadSchemaType.INTEGER
            )
            criadas.append(nome)

    qd.create_payload_index(
        config.COLECAO_ENTIDADES, "tipo", field_schema=models.PayloadSchemaType.KEYWORD
    )

    return criadas
