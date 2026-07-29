"""Normalização de texto para chaves/identificadores.

Vive em `comum` (não em `research/fragmentar.py`, onde nasceu) porque tanto a
escrita no acervo (`research.fragmentar`, `research.resolver_entidade`,
`research.gravar_grafo`) quanto a leitura pela busca (`search.estrategias.grafo`)
precisam da mesma normalização — e `research`/`search` nunca podem importar um
do outro.
"""
from __future__ import annotations

from shared.utils.text import strip_accents as sem_acento


def slug(texto: str) -> str:
    """'Machado de Assis' → 'machado-de-assis'."""
    limpo = sem_acento(texto or "").lower()
    return "-".join(p for p in "".join(
        c if c.isalnum() else " " for c in limpo
    ).split())
