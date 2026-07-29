"""Ponte para a fonte de livros (infrastructure.gutendex + infrastructure.parsing).
Único ponto que conhece a fonte dos livros.

Trocar/acrescentar fonte (Standard Ebooks, Wikisource) é mexer só aqui.
"""
from __future__ import annotations

from typing import Any

from application.parsing.parse_document import ParseDocument
from domain.parsing.book_structure import BookStructure
from infrastructure.gutendex.client import GutendexSource
from infrastructure.parsing.gutenberg_parser import GutenbergParser

_fonte: GutendexSource | None = None


def fonte() -> GutendexSource:
    global _fonte
    if _fonte is None:
        _fonte = GutendexSource()
    return _fonte


def obter_livro(referencia: int | str, idioma: str | None = None) -> BookStructure:
    """Id numérico ou termo de busca → BookStructure já parseado."""
    api = fonte()
    book_id = api.resolve_id(referencia, language=idioma)
    return ParseDocument(source=api, parser=GutenbergParser())(book_id)


def descobrir(termo: str, idioma: str | None = None, limite: int = 10) -> list[dict[str, Any]]:
    """Consulta o Gutendex em duas frentes (search e topic) e funde por id.

    `search` casa autor e título; `topic` casa assunto e estante. Um termo
    temático como "filosofia estoica" só aparece pela segunda.
    """
    api = fonte()
    encontrados: dict[int, dict[str, Any]] = {}
    for parametro in ("search", "topic"):
        brutos = api.search(
            termo if parametro == "search" else "",
            language=idioma,
            topic=termo if parametro == "topic" else None,
            limit=limite,
        )
        for bruto in brutos:
            encontrados.setdefault(bruto["id"], bruto)

    ordenados = sorted(
        encontrados.values(), key=lambda d: d.get("download_count", 0), reverse=True
    )
    return ordenados[:limite]
