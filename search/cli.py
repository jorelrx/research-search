"""Comando de busca: python -m search "<pergunta>"

Esta camada só LÊ do acervo. Não usa LLM: o resultado são as passagens
recuperadas. A única escrita permitida é o registro de pergunta sem resposta.
"""
from __future__ import annotations

import argparse
import sys
import time

from comum import config
from comum.modelos import Filtros
from comum.postgres import conectar
from . import lacuna
from .apresentar import imprimir
from .buscar import buscar
from .serializar import como_json


def _acervo_vazio() -> bool:
    with conectar() as conexao:
        total = conexao.execute(
            "SELECT count(*) FROM ingestao WHERE etapa = 'concluido'"
        ).fetchone()[0]
    return total == 0


def _filtros(lidos) -> Filtros:
    return Filtros(
        livros=lidos.livro or [],
        autores=lidos.autor or [],
        idioma=lidos.idioma,
        papel=lidos.papel,
        voz=lidos.voz,
    )


def _uma_pergunta(pergunta: str, lidos) -> int:
    if _acervo_vazio():
        lacuna.registrar(pergunta)
        print("acervo vazio — nenhum livro ingerido.")
        print('rode:  python -m research descobrir "<termo>"')
        return 1

    inicio = time.perf_counter()
    passagens, candidatos, avisos = buscar(pergunta, _filtros(lidos), top=lidos.top)
    milissegundos = int((time.perf_counter() - inicio) * 1000)

    if not passagens:
        lacuna.registrar(pergunta)
        print("\nnão encontrei nada no acervo para esta pergunta.")
        print(f"a pergunta foi registrada em {config.ARQUIVO_LACUNAS}")
        print('para ampliar o acervo:  python -m research descobrir "<termo>"')
        return 1

    if lidos.json:
        print(como_json(pergunta, passagens, candidatos, milissegundos, avisos))
    else:
        imprimir(pergunta, passagens, candidatos, milissegundos,
                 trecho=lidos.trecho, explicar=lidos.explicar, avisos=avisos)
    return 0


def main(argumentos: list[str] | None = None) -> int:
    # A apresentação usa caracteres Unicode (┌│└─·…); força UTF-8 no console
    # para não quebrar em terminais Windows com codepage legado (cp1252).
    # Mesmo padrão de gutendex_pro/cli.py.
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
    analisador.add_argument("--interativo", action="store_true",
                            help="carrega os modelos uma vez e aceita várias perguntas")
    analisador.add_argument("--livro", type=int, action="append")
    analisador.add_argument("--autor", action="append")
    analisador.add_argument("--idioma", default=None)
    analisador.add_argument("--papel", default=None)
    analisador.add_argument("--voz", default=None)
    analisador.add_argument("--top", type=int, default=config.TOP_PADRAO)
    analisador.add_argument("--trecho", type=int, default=120,
                            help="palavras exibidas por passagem (0 = texto inteiro)")
    analisador.add_argument("--explicar", action="store_true")
    analisador.add_argument("--json", action="store_true")
    lidos = analisador.parse_args(argumentos)

    if lidos.interativo:
        print("modo interativo — Ctrl+C para sair\n")
        while True:
            try:
                pergunta = input("pergunta> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if pergunta:
                _uma_pergunta(pergunta, lidos)
        return 0

    if not lidos.pergunta:
        analisador.error("informe a pergunta ou use --interativo")
    return _uma_pergunta(lidos.pergunta, lidos)


if __name__ == "__main__":
    sys.exit(main())
