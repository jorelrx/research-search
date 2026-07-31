"""Passage: a Result already hydrated with text and provenance, ready to display."""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.chunking.fragment import Fragment


@dataclass
class HydratedFragment:
    """A fragment plus the book/author context a Passage needs to display."""
    fragment: Fragment
    book_title: str
    author_names: list[str]
    url: str


@dataclass
class Passage:
    fragment: Fragment
    score: float
    strategies: list[str] = field(default_factory=list)
    scores_by_strategy: dict[str, float] = field(default_factory=dict)
    book_title: str = ""
    author_names: list[str] = field(default_factory=list)
    url: str = ""
    notes: list[dict[str, str]] = field(default_factory=list)
    neighbours: list[Fragment] = field(default_factory=list)
    # Cross-encoder score, when `--rerank` ran. None means it did not.
    rerank_score: float | None = None
