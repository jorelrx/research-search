"""assercao[] → nós Entidade + arestas MENCIONA/RELACIONA no Neo4j.

Puramente derivado do que já está em Postgres: não chama LLM, pode rodar de novo
a qualquer momento (mudou NIVEL_MODELO ou a fórmula) sem gastar um token.
Fórmula noisy-OR (§8 da spec): peso_final = 1 − Π(1 − pesoᵢ), onde pesoᵢ = nível
do modelo × confiança declarada. Concordância acumula: dois modelos fracos
concordando ultrapassam um forte sozinho.

**O produtório roda sobre MODELOS DISTINTOS, nunca sobre linhas de `assercao`.**
Uma linha de `assercao` não é evidência independente: o mesmo modelo dispara uma
linha por sentença em que a entidade aparece, e cada reingestão/re-enriquecimento
cria um `enriquecimento` novo que reprocessa o livro inteiro. Multiplicar linha a
linha satura o peso em ~1,0 para qualquer entidade minimamente frequente e
transforma "rodei o mesmo modelo determinístico 5 vezes" em "5 fontes
concordam". Por isso agregamos primeiro DENTRO de cada `(provedor, modelo)` —
`max(nivel × confianca)`, o voto mais forte daquele modelo — e só então aplicamos
noisy-OR ATRAVÉS de modelos distintos. `concordancia` conta `(provedor, modelo)`
distintos, coerente com `modelos` (que lista exatamente esses pares).
"""
from __future__ import annotations

from typing import Iterable

from infrastructure.persistence.neo4j.driver import driver
from comum.postgres import conectar


def _entidades_afetadas(cursor, livro_ids: list[int]) -> set[str]:
    cursor.execute(
        """
        SELECT sujeito FROM assercao WHERE livro_id = ANY(%s) AND tipo='mencao'
        UNION
        SELECT sujeito FROM assercao WHERE livro_id = ANY(%s) AND tipo='relacao'
        UNION
        SELECT objeto FROM assercao
         WHERE livro_id = ANY(%s) AND tipo='relacao' AND objeto IS NOT NULL
        """,
        (livro_ids, livro_ids, livro_ids),
    )
    return {linha[0] for linha in cursor.fetchall()}


def _pesos_por_modelo(linhas: list[tuple], indice_confianca: int, indice_nivel: int,
                       indice_provedor: int, indice_modelo: int) -> dict[str, float]:
    """`{"provedor:modelo": max(nivel × confianca)}` — um voto por modelo.

    Colapsa as N linhas que o mesmo modelo gerou (várias sentenças, vários
    passes) no seu voto mais forte, para que o noisy-OR só combine fontes
    genuinamente independentes.
    """
    pesos: dict[str, float] = {}
    for linha in linhas:
        chave = f"{linha[indice_provedor]}:{linha[indice_modelo]}"
        peso = linha[indice_nivel] * linha[indice_confianca]
        if peso > pesos.get(chave, 0.0):
            pesos[chave] = peso
    return pesos


def _noisy_or(pesos: Iterable[float]) -> float:
    complemento = 1.0
    for peso in pesos:
        complemento *= (1 - peso)
    return 1 - complemento


def _linhas_mencao(cursor, chave: str) -> list[tuple]:
    """(confianca, nivel, modelo, conteudo, provedor, origem_caminho, livro_id)."""
    cursor.execute(
        """
        SELECT a.confianca, e.nivel, e.modelo, a.conteudo, e.provedor,
               a.origem_caminho, a.livro_id
          FROM assercao a JOIN enriquecimento e ON e.id = a.enriquecimento_id
         WHERE a.sujeito = %s AND a.tipo = 'mencao'
        """,
        (chave,),
    )
    return cursor.fetchall()


def _gravar_entidade(tx, chave: str, linhas: list[tuple]) -> None:
    pesos = _pesos_por_modelo(linhas, 0, 1, 4, 2)
    nome_canonico = linhas[0][3].get("nome", chave)
    tipo = linhas[0][3].get("tipo", "conceito")
    aliases = sorted({l[3].get("nome", "") for l in linhas} - {nome_canonico, ""})
    tx.run(
        "MERGE (e:Entidade {chave: $chave}) "
        "SET e.nome_canonico=$nome, e.tipo=$tipo, e.aliases=$aliases, e.peso=$peso, "
        "    e.concordancia=$concordancia, e.nivel_max=$nivel_max, e.modelos=$modelos",
        chave=chave, nome=nome_canonico, tipo=tipo, aliases=aliases,
        peso=_noisy_or(pesos.values()),
        concordancia=len(pesos),
        nivel_max=max(l[1] for l in linhas), modelos=sorted(pesos),
    )
    por_fragmento: dict[str, list[tuple]] = {}
    for linha in linhas:
        por_fragmento.setdefault(f"{linha[6]}:{linha[5]}", []).append(linha)
    for chave_fragmento, grupo in por_fragmento.items():
        pesos_grupo = _pesos_por_modelo(grupo, 0, 1, 4, 2)
        tx.run(
            "MATCH (f:Fragmento {chave: $f_chave}), (e:Entidade {chave: $e_chave}) "
            "MERGE (f)-[m:MENCIONA]->(e) "
            "SET m.peso=$peso, m.concordancia=$concordancia, "
            "    m.nivel_max=$nivel_max, m.modelos=$modelos",
            f_chave=chave_fragmento, e_chave=chave,
            peso=_noisy_or(pesos_grupo.values()),
            concordancia=len(pesos_grupo),
            nivel_max=max(l[1] for l in grupo), modelos=sorted(pesos_grupo),
        )


def _linhas_relacao(cursor, livro_ids: list[int]) -> dict[tuple[str, str, str], list[tuple]]:
    cursor.execute(
        """
        SELECT a.sujeito, a.verbo, a.objeto, a.confianca, e.nivel, e.modelo,
               a.origem_caminho, e.provedor
          FROM assercao a JOIN enriquecimento e ON e.id = a.enriquecimento_id
         WHERE a.tipo = 'relacao'
           AND (a.sujeito, a.verbo, a.objeto) IN (
               SELECT DISTINCT sujeito, verbo, objeto FROM assercao
                WHERE livro_id = ANY(%s) AND tipo = 'relacao'
           )
        """,
        (livro_ids,),
    )
    grupos: dict[tuple[str, str, str], list[tuple]] = {}
    for linha in cursor.fetchall():
        grupos.setdefault((linha[0], linha[1], linha[2]), []).append(linha)
    return grupos


def _gravar_relacao(tx, sujeito: str, verbo: str, objeto: str, linhas: list[tuple]) -> None:
    pesos = _pesos_por_modelo(linhas, 3, 4, 7, 5)
    tx.run(
        "MATCH (s:Entidade {chave: $sujeito}), (o:Entidade {chave: $objeto}) "
        "MERGE (s)-[r:RELACIONA {verbo: $verbo}]->(o) "
        "SET r.peso=$peso, r.concordancia=$concordancia, "
        "    r.nivel_max=$nivel_max, r.modelos=$modelos, r.origens=$origens",
        sujeito=sujeito, objeto=objeto, verbo=verbo,
        peso=_noisy_or(pesos.values()),
        concordancia=len(pesos),
        nivel_max=max(l[4] for l in linhas), modelos=sorted(pesos),
        origens=sorted({l[6] for l in linhas}),
    )


def consolidar(livro_ids: list[int]) -> dict:
    with conectar() as conexao:
        with conexao.cursor() as cursor:
            chaves = _entidades_afetadas(cursor, livro_ids)
            linhas_por_entidade = {chave: _linhas_mencao(cursor, chave) for chave in chaves}
            grupos_relacao = _linhas_relacao(cursor, livro_ids)

    with driver().session() as sessao:
        for chave, linhas in linhas_por_entidade.items():
            if linhas:
                sessao.execute_write(_gravar_entidade, chave, linhas)
        for (sujeito, verbo, objeto), linhas in grupos_relacao.items():
            sessao.execute_write(_gravar_relacao, sujeito, verbo, objeto, linhas)

    return {"entidades": len(chaves)}
