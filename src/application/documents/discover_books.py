"""Use case: discover books by search term."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from domain.parsing.ports import BookSource

@dataclass
class DiscoverBooks:
    source: BookSource

    def __call__(self, term: str, language: str | None = None,
                 refresh: bool = False) -> dict[str, Any]:
        """Search Gutendex and return its raw answer: `results` plus `fronts`,
        each front's `count` and `next`.

        There is no result cap to pass on. Gutendex has no page-size parameter,
        so any cap would be a truncation of a page already fetched — the caller
        gets every row and is told, through `fronts`, how much was left behind.

        `refresh` is carried across without being interpreted: whether a query
        is answered from disk or from the network is the adapter's business,
        not this use case's.
        """
        if not hasattr(self.source, 'discover'):
            raise NotImplementedError("BookSource does not implement discover()")

        return self.source.discover(term, language=language, refresh=refresh)
