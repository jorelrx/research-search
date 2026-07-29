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
