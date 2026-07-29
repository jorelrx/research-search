"""Ponte para a fonte de livros (infrastructure.gutendex + infrastructure.parsing).
Único ponto que conhece a fonte dos livros.

Trocar/acrescentar fonte (Standard Ebooks, Wikisource) é mexer só aqui.
"""
from __future__ import annotations

from typing import Any

from application.documents.fetch_book import FetchBook
from application.documents.discover_books import DiscoverBooks
from domain.parsing.book_structure import BookStructure
from domain.parsing.ports import BookSource, DocumentParser
from infrastructure.gutendex.client import GutendexSource
from infrastructure.parsing.gutenberg_parser import GutenbergParser

_fonte: GutendexSource | None = None
_fetch_book: FetchBook | None = None
_discover_books: DiscoverBooks | None = None


def fonte() -> GutendexSource:
    global _fonte
    if _fonte is None:
        _fonte = GutendexSource()
    return _fonte


def _fetch_book_use_case() -> FetchBook:
    global _fetch_book
    if _fetch_book is None:
        _fetch_book = FetchBook(source=fonte(), parser=GutenbergParser())
    return _fetch_book


def _discover_books_use_case() -> DiscoverBooks:
    global _discover_books
    if _discover_books is None:
        _discover_books = DiscoverBooks(source=fonte())
    return _discover_books


def obter_livro(referencia: int | str, idioma: str | None = None) -> BookStructure:
    """Id numérico ou termo de busca → BookStructure já parseado."""
    api = fonte()
    book_id = api.resolve_id(referencia, language=idioma)
    _, structure = _fetch_book_use_case()(book_id)
    return structure


def descobrir(termo: str, idioma: str | None = None, limite: int = 10) -> list[dict[str, Any]]:
    """Consulta o Gutendex em duas frentes (search e topic) e funde por id.

    `search` casa autor e título; `topic` casa assunto e estante. Um termo
    temático como "filosofia estoica" só aparece pela segunda.
    """
    return _discover_books_use_case()(termo, language=idioma, limit=limite)
