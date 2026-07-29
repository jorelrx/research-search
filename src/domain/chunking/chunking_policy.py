"""Chunking rules as data. No I/O, no environment."""
from __future__ import annotations

from dataclasses import dataclass

# Roles whose text belongs to the editorial apparatus, not to the author.
EDITORIAL_ROLES = frozenset({
    "preface", "introduction", "notes", "appendix",
    "glossary", "index", "bibliography",
    "dedication", "epigraph", "acknowledgements", "prologue", "epilogue",
    "afterword", "errata", "biography", "table_of_contents", "list_of_illustrations",
    "transcriber_note",
})


@dataclass(frozen=True)
class ChunkingPolicy:
    target: int
    ceiling: int
    minimum: int
    editorial_roles: frozenset[str] = EDITORIAL_ROLES


@dataclass(frozen=True)
class WindowPolicy:
    target: int
    overlap_sentences: int
