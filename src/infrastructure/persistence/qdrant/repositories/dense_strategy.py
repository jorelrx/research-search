"""Dense retrieval. Resolves paraphrase: 'act without being shaken' finds 'apatheia'.

Knows nothing about the other strategies. Returns Result[] and that's it.
"""
from __future__ import annotations

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from .filters import qdrant_filter

NAME = "dense"


class DenseStrategy:
    """Implements domain.retrieval.strategy.RetrievalStrategy."""

    name = NAME

    def __init__(self, collection: str | None = None):
        """`collection` overrides the configured one — how an experiment reads a
        throwaway index without overwriting production's."""
        self._collection = collection

    @property
    def collection(self) -> str:
        return self._collection or settings().fragments_collection

    def execute(self, query: Query, filters: Filters, limit: int = 60) -> list[Result]:
        found = client().query_points(
            collection_name=self.collection,
            query=query.dense,
            using="dense",
            query_filter=qdrant_filter(filters),
            limit=limit,
            with_payload=True,
            timeout=max(1, settings().strategy_timeout),
        ).points
        return [
            Result(book_id=p.payload["book_id"], path=p.payload["path"],
                   score=float(p.score), strategy=NAME)
            for p in found
        ]
