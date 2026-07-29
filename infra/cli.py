"""Comandos de infraestrutura: python -m infra <comando>"""
from __future__ import annotations

import argparse
import sys

from comum import config, neo4j, postgres, qdrant
from . import ciclo


def _status() -> int:
    problemas = 0
    for nome, ok, detalhe in ciclo.situacao():
        marca = "ok  " if ok else "FORA"
        print(f"  {marca}  {nome:9s}  {detalhe}")
        problemas += 0 if ok else 1

    if problemas == 0:
        with postgres.conectar() as conexao:
            livros = conexao.execute("SELECT count(*) FROM livro").fetchone()[0]
            # dois totais porque os destinos são diferentes: o Neo4j recebe todo
            # fragmento, o Qdrant só os indexáveis (ver research.gravar_vetores).
            # Comparar o total cru com o Qdrant acusaria divergência permanente
            # em qualquer acervo com fragmento não-indexável.
            # Desde a indexação por trecho (N pontos por fragmento), o Qdrant
            # sempre tem MAIS pontos que fragmentos indexáveis, por construção —
            # cada fragmento vira vários trechos. Só `qd < indexáveis` é problema
            # real (pontos faltando); `qd > indexáveis` é o estado esperado.
            fragmentos_pg, indexaveis_pg = conexao.execute(
                "SELECT count(*), count(*) FILTER (WHERE indexavel) FROM fragmento"
            ).fetchone()
        fragmentos_qd = qdrant.cliente().count(
            collection_name=config.COLECAO_FRAGMENTOS
        ).count
        with neo4j.driver().session() as sessao:
            fragmentos_neo = sessao.run(
                "MATCH (f:Fragmento) RETURN count(f) AS n"
            ).single()["n"]

        print(f"\n  acervo: {livros} livros · {fragmentos_pg} fragmentos "
              f"({indexaveis_pg} indexáveis)")
        if fragmentos_qd < indexaveis_pg or fragmentos_pg != fragmentos_neo:
            print(f"  ! divergência entre bancos: postgres={fragmentos_pg} "
                  f"(indexáveis={indexaveis_pg}) qdrant={fragmentos_qd} "
                  f"neo4j={fragmentos_neo}")
            print("    rode:  python -m research listar   (mostra por livro)")
    else:
        print(f"\n  {problemas} serviço(s) fora. rode:  python -m infra start")
    return 1 if problemas else 0


def _reset() -> int:
    print("Isto APAGA todos os dados dos três bancos, sem volta.")
    if input('digite "APAGAR" para confirmar: ').strip() != "APAGAR":
        print("cancelado.")
        return 1
    ciclo.zerar()
    ciclo.subir()
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m infra", description="Infraestrutura do acervo semântico."
    )
    analisador.add_argument(
        "comando", choices=["start", "stop", "status", "reset"],
        help="start: sobe e provisiona · stop: derruba · status: saúde · reset: apaga tudo",
    )
    lidos = analisador.parse_args(argumentos)

    if lidos.comando == "start":
        ciclo.subir()
        return 0
    if lidos.comando == "stop":
        ciclo.derrubar()
        return 0
    if lidos.comando == "status":
        return _status()
    return _reset()


if __name__ == "__main__":
    sys.exit(main())
