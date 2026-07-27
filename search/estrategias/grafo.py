"""E5 — grafo de entidades. Multi-hop: entidade → relação → fragmentos de origem.

Entrada determinística, sem LLM (§9 da spec mestre): casa n-gramas da pergunta
contra Entidade.nome_canonico/aliases; se falhar, similaridade do vetor denso
do nome na coleção `entidades` (>0,92). Não conhece nenhuma outra estratégia,
nem se a Entidade veio da extração grátis ou do LLM.
"""
from __future__ import annotations

from comum import config
from comum.bge import codificar_pergunta
from comum.modelos import Filtros, Resultado
from comum.neo4j import driver
from comum.qdrant import cliente
from comum.texto import slug
from ..preparar import Consulta

NOME = "grafo"
_LIMIAR_SIMILARIDADE = 0.92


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


def _casar_por_similaridade(pergunta: str) -> str | None:
    denso, _ = codificar_pergunta(pergunta)
    achados = cliente().query_points(
        collection_name=config.COLECAO_ENTIDADES, query=denso, using="denso", limit=1,
    ).points
    if achados and achados[0].score > _LIMIAR_SIMILARIDADE:
        return achados[0].payload["chave"]
    return None


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    chave = _casar_por_nome(consulta.ngramas) or _casar_por_similaridade(consulta.texto)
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
