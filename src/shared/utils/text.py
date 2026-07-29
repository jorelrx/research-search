"""Text normalisation for keys and identifiers.

Port of `gutendex_pro/texto.py::sem_acento` — replicated exactly (NFD
decomposition + drop of non-spacing marks, category `Mn`), not the more
common NFKD/`combining()` idiom, because `slug` feeds entity keys written to
the graph and a different accent-stripping algorithm changes a node's key.
"""
from __future__ import annotations

import unicodedata


def strip_accents(text: str) -> str:
    """'Ação' -> 'Acao'."""
    normalised = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in normalised if unicodedata.category(c) != "Mn")


def slug(text: str) -> str:
    """'Machado de Assis' -> 'machado-de-assis'."""
    clean = strip_accents(text or "").lower()
    return "-".join(
        part for part in "".join(
            c if c.isalnum() else " " for c in clean
        ).split()
    )
