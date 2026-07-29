"""Comandos de pesquisa: python -m research <comando>

Esta camada só ESCREVE no acervo. Nunca lê para responder pergunta.
"""
from __future__ import annotations

import argparse
import sys

from qdrant_client import models

from comum import config
from comum.postgres import conectar
from infrastructure.persistence.neo4j.driver import driver
from infrastructure.persistence.qdrant.client import client as cliente
from . import consolidar as modulo_consolidar
from . import enriquecer as modulo_enriquecer
from . import ingerir as modulo_ingerir
from .fonte import descobrir


def _descobrir(lidos) -> int:
    achados = descobrir(lidos.termo, idioma=lidos.idioma, limite=lidos.limite)
    if not achados:
        print("nada encontrado.")
        return 1
    print(f"\n {'id':>7}  {'título':45s} {'autor':28s} {'idi':4s} {'downloads':>10s}")
    for bruto in achados:
        autores = ", ".join(a["name"] for a in bruto.get("authors", [])) or "—"
        idiomas = ",".join(bruto.get("languages", []))
        print(f" {bruto['id']:>7}  {bruto['title'][:45]:45s} {autores[:28]:28s} "
              f"{idiomas[:4]:4s} {bruto.get('download_count', 0):>10,}")
    ids = " ".join(str(b["id"]) for b in achados[:5])
    print(f"\n ingerir:  python -m research ingerir {ids}\n")

    if lidos.ingerir_todos:
        for bruto in achados:
            modulo_ingerir.ingerir(bruto["id"], forcar=lidos.forcar)
    return 0


def _ingerir(lidos) -> int:
    ok, falhos = 0, []
    for livro_id in lidos.ids:
        try:
            modulo_ingerir.ingerir(livro_id, forcar=lidos.forcar)
            ok += 1
        except Exception as erro:                                  # noqa: BLE001
            print(f"    FALHOU: {erro}\n")
            falhos.append(livro_id)
    print(f"balanço: {ok} ingeridos · {len(falhos)} falhos"
          + (f" ({', '.join(map(str, falhos))})" if falhos else ""))
    return 1 if falhos else 0


def _enriquecer(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_enriquecer.enriquecer(livro_id)
    return 0


def _consolidar(lidos) -> int:
    resultado = modulo_consolidar.consolidar(lidos.ids)
    print(f"consolidado: {resultado['entidades']} entidades afetadas")
    return 0


def _listar() -> int:
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT l.id, l.titulo, l.cobertura,
                   count(f.caminho) AS fragmentos,
                   count(f.caminho) FILTER (WHERE f.indexavel) AS fragmentos_indexaveis,
                   coalesce(i.etapa, 'sem ingestão') AS etapa
              FROM livro l
              LEFT JOIN fragmento f ON f.livro_id = l.id
              LEFT JOIN ingestao  i ON i.livro_id = l.id
             GROUP BY l.id, l.titulo, l.cobertura, i.etapa
             ORDER BY l.id
            """
        ).fetchall()
    if not linhas:
        print("acervo vazio. rode:  python -m research descobrir \"<termo>\"")
        return 0

    print(f"\n {'id':>7}  {'título':40s} {'cob':>6s} {'pg':>6s} {'idx':>6s} "
          f"{'qd':>6s} {'neo':>6s}  etapa")
    # `pg` conta todos os fragmentos (é com esse total que o Neo4j tem de bater),
    # `idx` conta só os indexáveis — únicos que `gravar_vetores` manda pro Qdrant.
    # Comparar `pg` com o Qdrant marcaria como "parcial", para sempre, todo livro
    # que tenha ao menos um fragmento não-indexável, sem defeito algum.
    # Desde a indexação por trecho (N pontos por fragmento), `qd` é sempre MAIOR
    # que `idx` por construção — cada fragmento indexável vira vários pontos.
    # Só `qd < idx` indica problema real (pontos faltando).
    for livro_id, titulo, cobertura, fragmentos_pg, indexaveis_pg, etapa in linhas:
        fragmentos_qd = cliente().count(
            collection_name=config.COLECAO_FRAGMENTOS,
            count_filter=models.Filter(must=[
                models.FieldCondition(key="livro_id", match=models.MatchValue(value=livro_id))
            ]),
        ).count
        with driver().session() as sessao:
            fragmentos_neo = sessao.run(
                "MATCH (f:Fragmento {livro_id: $id}) RETURN count(f) AS n", id=livro_id
            ).single()["n"]

        etapa_exibida = etapa
        if etapa == "concluido" and (fragmentos_qd < indexaveis_pg
                                      or fragmentos_pg != fragmentos_neo):
            etapa_exibida = "parcial"
        print(f" {livro_id:>7}  {titulo[:40]:40s} {cobertura or 0:>6.1%} "
              f"{fragmentos_pg:>6} {indexaveis_pg:>6} {fragmentos_qd:>6} "
              f"{fragmentos_neo:>6}  {etapa_exibida}")
    print()
    return 0


def _remover(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_ingerir.remover(livro_id)
        print(f"removido: {livro_id}")
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m research",
        description="Pesquisa livros e escreve no acervo.",
    )
    sub = analisador.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("descobrir", help="procura candidatos no Gutendex")
    p.add_argument("termo")
    p.add_argument("--idioma", default=None)
    p.add_argument("--limite", type=int, default=10)
    p.add_argument("--ingerir-todos", action="store_true", dest="ingerir_todos")
    p.add_argument("--forcar", action="store_true")

    p = sub.add_parser("ingerir", help="estrutura e grava no acervo")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--forcar", action="store_true",
                   help="ignora a porta de cobertura mínima")

    p = sub.add_parser("enriquecer",
                       help="roda só a etapa de conhecimento (LLM) sobre livro já ingerido")
    p.add_argument("ids", nargs="+", type=int)

    p = sub.add_parser("consolidar",
                       help="reconsolida assercao[] -> grafo, sem chamar LLM")
    p.add_argument("ids", nargs="+", type=int)

    sub.add_parser("listar", help="mostra o acervo atual")

    p = sub.add_parser("remover", help="apaga o livro dos bancos")
    p.add_argument("ids", nargs="+", type=int)

    lidos = analisador.parse_args(argumentos)
    if lidos.comando == "descobrir":
        return _descobrir(lidos)
    if lidos.comando == "ingerir":
        return _ingerir(lidos)
    if lidos.comando == "enriquecer":
        return _enriquecer(lidos)
    if lidos.comando == "consolidar":
        return _consolidar(lidos)
    if lidos.comando == "listar":
        return _listar()
    return _remover(lidos)


if __name__ == "__main__":
    sys.exit(main())
