"""Sparse retrieval (lexical weights learned by BGE-M3).

Resolves rare terms, proper names, and period spelling ('elle', 'sciencia'),
where the dense vector — trained on modern language — misses.

A ranking whose best score falls below `sparse_min_top_score` is dropped
whole: it means the question shares almost no token with the corpus (a
Portuguese question against an English acervo), and RRF — which reads
positions, never scores — would let that noise vote at full weight.
"""
from __future__ import annotations

from qdrant_client import models

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from .filters import qdrant_filter

NAME = "sparse"


class SparseStrategy:
    """Implements domain.retrieval.strategy.RetrievalStrategy."""

    name = NAME

    def __init__(self, min_top_score: float | None = None,
                 collection: str | None = None):
        """`min_top_score` overrides the configured floor. Measurement passes
        0.0 to see the ranking the floor would have hidden. `collection`
        overrides the configured one — how an experiment reads a throwaway
        index without overwriting production's."""
        self._min_top_score = min_top_score
        self._collection = collection

    @property
    def min_top_score(self) -> float:
        if self._min_top_score is not None:
            return self._min_top_score
        return settings().sparse_min_top_score

    @property
    def collection(self) -> str:
        return self._collection or settings().fragments_collection

    def execute(self, query: Query, filters: Filters, limit: int = 60) -> list[Result]:
        if not query.sparse:
            return []
        vector = models.SparseVector(
            indices=list(query.sparse.keys()), values=list(query.sparse.values()),
        )
        found = client().query_points(
            collection_name=self.collection,
            query=vector,
            using="sparse",
            query_filter=qdrant_filter(filters),
            limit=limit,
            with_payload=True,
            timeout=max(1, settings().strategy_timeout),
        ).points
        if not found or float(found[0].score) < self.min_top_score:
            return []
        return [
            Result(book_id=p.payload["book_id"], path=p.payload["path"],
                   score=float(p.score), strategy=NAME)
            for p in found
        ]
