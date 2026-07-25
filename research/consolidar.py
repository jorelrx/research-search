"""assercao[] → nós Entidade + arestas MENCIONA/RELACIONA no Neo4j.

Puramente derivado do que já está em Postgres: não chama LLM, pode rodar de novo
a qualquer momento (mudou NIVEL_MODELO ou a fórmula) sem gastar um token.
Fórmula noisy-OR (§8 da spec): peso_final = 1 − Π(1 − pesoᵢ), onde pesoᵢ = nível
do modelo × confiança declarada. Concordância acumula: dois modelos fracos
concordando ultrapassam um forte sozinho.
"""
from __future__ import annotations

from comum.neo4j import driver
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


def _noisy_or(linhas: list[tuple], indice_confianca: int, indice_nivel: int) -> float:
    complemento = 1.0
    for linha in linhas:
        complemento *= (1 - linha[indice_nivel] * linha[indice_confianca])
    return 1 - complemento


def _linhas_mencao(cursor, chave: str) -> list[tuple]:
    """(confianca, nivel, modelo, conteudo, enriquecimento_id, origem_caminho, livro_id)."""
    cursor.execute(
        """
        SELECT a.confianca, e.nivel, e.modelo, a.conteudo, a.enriquecimento_id,
               a.origem_caminho, a.livro_id
          FROM assercao a JOIN enriquecimento e ON e.id = a.enriquecimento_id
         WHERE a.sujeito = %s AND a.tipo = 'mencao'
        """,
        (chave,),
    )
    return cursor.fetchall()


def _gravar_entidade(tx, chave: str, linhas: list[tuple]) -> None:
    peso_final = _noisy_or(linhas, 0, 1)
    nome_canonico = linhas[0][3].get("nome", chave)
    tipo = linhas[0][3].get("tipo", "conceito")
    aliases = sorted({l[3].get("nome", "") for l in linhas} - {nome_canonico, ""})
    tx.run(
        "MERGE (e:Entidade {chave: $chave}) "
        "SET e.nome_canonico=$nome, e.tipo=$tipo, e.aliases=$aliases, e.peso=$peso, "
        "    e.concordancia=$concordancia, e.nivel_max=$nivel_max, e.modelos=$modelos",
        chave=chave, nome=nome_canonico, tipo=tipo, aliases=aliases, peso=peso_final,
        concordancia=len({l[4] for l in linhas}),
        nivel_max=max(l[1] for l in linhas), modelos=sorted({l[2] for l in linhas}),
    )
    por_fragmento: dict[str, list[tuple]] = {}
    for linha in linhas:
        por_fragmento.setdefault(f"{linha[6]}:{linha[5]}", []).append(linha)
    for chave_fragmento, grupo in por_fragmento.items():
        tx.run(
            "MATCH (f:Fragmento {chave: $f_chave}), (e:Entidade {chave: $e_chave}) "
            "MERGE (f)-[m:MENCIONA]->(e) "
            "SET m.peso=$peso, m.concordancia=$concordancia, "
            "    m.nivel_max=$nivel_max, m.modelos=$modelos",
            f_chave=chave_fragmento, e_chave=chave, peso=_noisy_or(grupo, 0, 1),
            concordancia=len({l[4] for l in grupo}),
            nivel_max=max(l[1] for l in grupo), modelos=sorted({l[2] for l in grupo}),
        )


def _linhas_relacao(cursor, livro_ids: list[int]) -> dict[tuple[str, str, str], list[tuple]]:
    cursor.execute(
        """
        SELECT a.sujeito, a.verbo, a.objeto, a.confianca, e.nivel, e.modelo,
               a.origem_caminho, a.enriquecimento_id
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
    tx.run(
        "MATCH (s:Entidade {chave: $sujeito}), (o:Entidade {chave: $objeto}) "
        "MERGE (s)-[r:RELACIONA {verbo: $verbo}]->(o) "
        "SET r.peso=$peso, r.concordancia=$concordancia, "
        "    r.nivel_max=$nivel_max, r.modelos=$modelos, r.origens=$origens",
        sujeito=sujeito, objeto=objeto, verbo=verbo, peso=_noisy_or(linhas, 3, 4),
        concordancia=len({l[7] for l in linhas}),
        nivel_max=max(l[4] for l in linhas), modelos=sorted({l[5] for l in linhas}),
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
