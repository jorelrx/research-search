"""Restrictions coming from CLI flags. None is inferred from the question."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Filters:
    books: list[int] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    language: str | None = None
    role: str | None = None
    voice: str | None = None

    def empty(self) -> bool:
        return not (self.books or self.authors or self.language or self.role or self.voice)
