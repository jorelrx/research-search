"""Interface de linha de comando: argumentos, impressão de árvore, estatísticas e avisos."""
from __future__ import annotations

import argparse
import sys
from typing import Any, List, Optional

import requests

from .cliente import GutendexClient


# ===========================================================================
# 10. CLI
# ===========================================================================

def main(argv: Optional[List[str]] = None) -> int:
    # A árvore usa caracteres Unicode (ex.: ▣); força UTF-8 no console para não
    # quebrar em terminais Windows com codepage legado (cp1252).
    for fluxo in (sys.stdout, sys.stderr):
        reconfig = getattr(fluxo, "reconfigure", None)
        if reconfig is not None:
            try:
                reconfig(encoding="utf-8")
            except (ValueError, OSError):
                pass

    parser = argparse.ArgumentParser(
        description="Estrutura padronizada de alto nível para qualquer livro do Gutenberg.")
    parser.add_argument("referencia", nargs="?", default="", help="id ou termo de busca")
    parser.add_argument("--id", type=int, help="id do ebook")
    parser.add_argument("--idioma", help="filtro de idioma na busca")
    parser.add_argument("--arvore", action="store_true", help="imprime a árvore")
    parser.add_argument("--trechos", type=int, default=0, help="N parágrafos por nó na árvore")
    parser.add_argument("--json", dest="saida", help="arquivo .json de saída")
    parser.add_argument("--sem-cache", action="store_true")
    parser.add_argument("--v5", action="store_true",
                        help="usa o contrato V5 (divisoes[] recursivo) em vez do V4")
    args = parser.parse_args(argv)

    referencia: Any = args.id if args.id else args.referencia
    if not referencia:
        parser.error("informe o id ou um termo de busca")

    cli = GutendexClient(cache_dir=None if args.sem_cache else ".cache_gutendex")
    obter = cli.obter_v5 if args.v5 else cli.obter
    try:
        livro = obter(referencia, idioma=args.idioma)
    except (requests.RequestException, RuntimeError, LookupError) as erro:
        print(f"[erro] {erro}", file=sys.stderr)
        return 1

    if args.arvore or not args.saida:
        print(livro.arvore(max_paragrafos=args.trechos))
    e = livro.estatisticas
    print(f"\npré: {e.n_pre_textual} | corpo: {e.n_capitulos} cap, {e.n_subcapitulos} subcap, "
          f"{e.n_secoes} seç | pós: {e.n_pos_textual} | {e.n_paragrafos} parágrafos | "
          f"{e.n_notas_rodape} notas | confiança {livro.diagnostico.confianca:.2f}")
    for aviso in livro.diagnostico.avisos:
        print(f"  aviso: {aviso}")

    if args.saida:
        livro.para_json(args.saida)
        print(f"JSON salvo em: {args.saida}")
    return 0
