"""Chunking rules as data. No I/O, no environment."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ChunkingPolicy:
    """`editorial_roles` and `fts_configs` have no default on purpose.

    Both are Postgres' vocabulary (`division_role.editorial`,
    `language.fts_config`). A default here would be a second copy that a
    caller could silently keep using after the table changed.
    """
    target: int
    ceiling: int
    minimum: int
    editorial_roles: frozenset[str]
    fts_configs: Mapping[str, str]


@dataclass(frozen=True)
class WindowPolicy:
    target: int
    overlap_sentences: int
