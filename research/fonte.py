"""Ponte para o gutendex_pro. Único ponto que conhece a fonte dos livros.

Trocar/acrescentar fonte (Standard Ebooks, Wikisource) é mexer só aqui.
"""
from __future__ import annotations

from typing import Any

from gutendex_pro import GutendexClient
from gutendex_pro.modelos_v5 import LivroV5

_cliente: GutendexClient | None = None


def cliente() -> GutendexClient:
    global _cliente
    if _cliente is None:
        _cliente = GutendexClient()
    return _cliente


def obter_livro(referencia: int | str, idioma: str | None = None) -> LivroV5:
    """Id numérico ou termo de busca → LivroV5 já parseado."""
    return cliente().obter_v5(referencia, idioma=idioma)


def descobrir(termo: str, idioma: str | None = None, limite: int = 10) -> list[dict[str, Any]]:
    """Consulta o Gutendex em duas frentes (search e topic) e funde por id.

    `search` casa autor e título; `topic` casa assunto e estante. Um termo
    temático como "filosofia estoica" só aparece pela segunda.
    """
    api = cliente()
    encontrados: dict[int, dict[str, Any]] = {}
    for parametro in ("search", "topic"):
        brutos = api._buscar_brutos(                              # noqa: SLF001
            termo if parametro == "search" else "",
            idioma=idioma,
            topico=termo if parametro == "topic" else None,
            limite=limite,
        )
        for bruto in brutos:
            encontrados.setdefault(bruto["id"], bruto)

    ordenados = sorted(
        encontrados.values(), key=lambda d: d.get("download_count", 0), reverse=True
    )
    return ordenados[:limite]
