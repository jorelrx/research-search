"""What a strategy returns. All of them return exactly this."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Result:
    book_id: int
    path: str
    score: float
    strategy: str

    @property
    def key(self) -> str:
        return f"{self.book_id}:{self.path}"


@dataclass(frozen=True)
class BookHit:
    """A book-level match. No path, because there is no passage — this comes
    from the catalogue vector, not from the text."""
    book_id: int
    score: float
