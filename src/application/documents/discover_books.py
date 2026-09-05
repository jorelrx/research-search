"""Use case: discover books by search term."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from domain.parsing.ports import BookSource

@dataclass
class DiscoverBooks:
    source: BookSource

    def __call__(self, term: str, language: str | None = None, limit: int = 10,
                 refresh: bool = False) -> list[dict]:
        """Search Gutendex and return raw API results.

        `refresh` is carried across without being interpreted: whether a query
        is answered from disk or from the network is the adapter's business,
        not this use case's.
        """
        if not hasattr(self.source, 'discover'):
            raise NotImplementedError("BookSource does not implement discover()")

        return self.source.discover(term, language=language, limit=limit,
                                    refresh=refresh)
