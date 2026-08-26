"""Comando de busca: python -m search "<pergunta>"

Wrapper fino sobre `presentation.cli.commands.search` (a nova busca em
camadas) — mantém a CLI e as flags em português funcionando enquanto a busca
em camadas (Tarefa 10) não vira o único ponto de entrada.

NOTA (conversão para API, 2026-08): `presentation.cli.commands.search` foi
removido — este wrapper está quebrado (ImportError) e órfão, sem nenhum
console_script ou teste que o alcance. Candidato a remoção.
"""
from __future__ import annotations

import argparse
import sys

from domain.retrieval.filters import Filters
from infrastructure.config.settings import settings
from presentation.cli.commands.search import _acervo_empty, _ask, _build_search_acervo
from application.retrieval.log_unanswered import LogUnanswered
from infrastructure.logging.unanswered_log import FileUnansweredLog
from presentation.progress.rich_reporter import RichProgress


class _Args(argparse.Namespace):
    """Adapta os nomes de flag em português para os que `_ask`/`_filters` esperam."""


def main(argumentos: list[str] | None = None) -> int:
    for fluxo in (sys.stdout, sys.stderr):
        reconfig = getattr(fluxo, "reconfigure", None)
        if reconfig is not None:
            try:
                reconfig(encoding="utf-8")
            except (ValueError, OSError):
                pass

    analisador = argparse.ArgumentParser(
        prog="python -m search", description="Busca no acervo. Não usa LLM."
    )
    analisador.add_argument("pergunta", nargs="?", default=None)
    analisador.add_argument("--interativo", action="store_true")
    analisador.add_argument("--livro", type=int, action="append")
    analisador.add_argument("--autor", action="append")
    analisador.add_argument("--idioma", default=None)
    analisador.add_argument("--papel", default=None)
    analisador.add_argument("--voz", default=None)
    analisador.add_argument("--top", type=int, default=None)
    analisador.add_argument("--trecho", type=int, default=120)
    analisador.add_argument("--explicar", action="store_true")
    analisador.add_argument("--json", action="store_true")
    lidos = analisador.parse_args(argumentos)

    args = _Args(
        book=lidos.livro, author=lidos.autor, language=lidos.idioma,
        role=lidos.papel, voice=lidos.voz, top=lidos.top,
        excerpt=lidos.trecho, explain=lidos.explicar, json=lidos.json,
    )

    with RichProgress() as progresso:
        progresso.begin_stage("carregando o modelo de embeddings")
        try:
            search_acervo = _build_search_acervo(progresso)
        finally:
            progresso.end_stage()
        log_unanswered = LogUnanswered(FileUnansweredLog())

        if lidos.interativo:
            print("modo interativo — Ctrl+C para sair\n")
            while True:
                try:
                    # O painel continua redesenhando entre etapas: pausar é o
                    # que impede o prompt de brigar pelo cursor.
                    with progresso.paused():
                        pergunta = input("pergunta> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 0
                if pergunta:
                    _ask(search_acervo, log_unanswered, pergunta, args, progresso)

        if not lidos.pergunta:
            analisador.error("informe a pergunta ou use --interativo")
        return _ask(search_acervo, log_unanswered, lidos.pergunta, args, progresso)


if __name__ == "__main__":
    sys.exit(main())
