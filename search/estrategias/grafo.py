"""E5 — grafo de entidades. Multi-hop: entidade → relação → fragmentos de origem.

Entrada determinística, sem LLM (§9 da spec mestre): casa n-gramas da pergunta
contra Entidade.nome_canonico/aliases; se falhar, similaridade do vetor denso
de cada N-GRAMA contra a coleção `entidades` (>0,92). Não conhece nenhuma outra
estratégia, nem se a Entidade veio da extração grátis ou do LLM.
"""
from __future__ import annotations

from comum import config
from infrastructure.embeddings.bge_m3 import encode_documents as codificar_documentos
from comum.modelos import Filtros, Resultado
from infrastructure.persistence.neo4j.driver import driver
from comum.qdrant import cliente
from comum.texto import slug
from ..preparar import Consulta

NOME = "grafo"
_LIMIAR_SIMILARIDADE = 0.92
_MAX_CANDIDATOS = 8


def _casar_por_nome(ngramas: list[str]) -> str | None:
    """Compara os n-gramas normalizados contra nome_canonico/aliases.

    `Entidade.chave` já é `"entidade:" + slug(nome)` (ver
    `research.resolver_entidade`) — mas `nome_canonico`/`aliases` gravados no
    nó (`research.consolidar`) são texto bruto, sem normalização. Cypher não
    tem `sem_acento`/unicode-fold nativo sem APOC, então a comparação é feita
    aqui, em Python, com a mesma `slug()` usada na escrita. O acervo é
    pequeno — cabe trazer todas as entidades por consulta.
    """
    normalizados = {slug(n) for n in ngramas if n}
    if not normalizados:
        return None
    with driver().session() as sessao:
        entidades = sessao.run(
            "MATCH (e:Entidade) "
            "RETURN e.chave AS chave, e.nome_canonico AS nome_canonico, "
            "       coalesce(e.aliases, []) AS aliases"
        ).data()
    for entidade in entidades:
        nomes = [entidade["nome_canonico"], *entidade["aliases"]]
        if any(nome and slug(nome) in normalizados for nome in nomes):
            return entidade["chave"]
    return None


def _casar_por_similaridade(ngramas: list[str]) -> str | None:
    """Último recurso: n-grama ≈ nome de entidade, por vetor denso.

    Compara CADA N-GRAMA contra a coleção `entidades` — nunca a pergunta
    inteira. Os pontos de `entidades` guardam o vetor de um NOME isolado
    (`research.resolver_entidade` grava `codificar_pergunta(nome)`), e o BGE-M3
    não produz similaridade >0,92 entre uma pergunta completa e um nome solto:
    codificar a pergunta deixava este fallback como código morto e ainda gastava
    um forward pass redundante (o vetor da pergunta inteira já existe pronto em
    `consulta.denso`, calculado em `preparar`).

    Os candidatos vão do n-grama mais longo para o mais curto — n-grama maior é
    nome mais específico, e "república de platão" deve ganhar de "platão". Todos
    são codificados num único lote, para caber no TIMEOUT_ESTRATEGIA.
    """
    candidatos = sorted({n.strip() for n in ngramas if n and n.strip()},
                         key=lambda n: (-len(n.split()), n))[:_MAX_CANDIDATOS]
    if not candidatos:
        return None
    densos, _ = codificar_documentos(candidatos)
    for denso in densos:
        achados = cliente().query_points(
            collection_name=config.COLECAO_ENTIDADES, query=denso, using="denso",
            limit=1, with_payload=True,
        ).points
        if achados and achados[0].score > _LIMIAR_SIMILARIDADE:
            return achados[0].payload["chave"]
    return None


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    chave = _casar_por_nome(consulta.ngramas) or _casar_por_similaridade(consulta.ngramas)
    if not chave:
        return []

    with driver().session() as sessao:
        registros = sessao.run(
            """
            MATCH (e:Entidade {chave: $chave})<-[m:MENCIONA]-(f:Fragmento)
            RETURN f.livro_id AS livro_id, f.caminho AS caminho, m.peso AS peso
            UNION
            MATCH (e:Entidade {chave: $chave})-[:RELACIONA]-(:Entidade)<-[m:MENCIONA]-(f:Fragmento)
            RETURN f.livro_id AS livro_id, f.caminho AS caminho, m.peso AS peso
            """,
            chave=chave,
        ).data()

    if filtros.livros:
        registros = [r for r in registros if r["livro_id"] in filtros.livros]
    registros.sort(key=lambda r: r["peso"] or 0.0, reverse=True)

    return [
        Resultado(livro_id=r["livro_id"], caminho=r["caminho"],
                  score=float(r["peso"] or 0.5), estrategia=NOME)
        for r in registros[:limite]
    ]
