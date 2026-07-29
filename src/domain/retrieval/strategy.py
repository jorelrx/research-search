"""A retrieval strategy: query in, ranked Result[] out. Knows nothing about
the others, nor about fusion."""
from __future__ import annotations

from typing import Protocol

from .filters import Filters
from .query import Query
from .result import Result


class RetrievalStrategy(Protocol):
    name: str

    def execute(self, query: Query, filters: Filters, limit: int) -> list[Result]: ...
