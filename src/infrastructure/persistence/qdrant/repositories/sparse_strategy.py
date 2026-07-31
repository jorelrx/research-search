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

    def execute(self, query: Query, filters: Filters, limit: int = 60) -> list[Result]:
        if not query.sparse:
            return []
        vector = models.SparseVector(
            indices=list(query.sparse.keys()), values=list(query.sparse.values()),
        )
        found = client().query_points(
            collection_name=settings().fragments_collection,
            query=vector,
            using="sparse",
            query_filter=qdrant_filter(filters),
            limit=limit,
            with_payload=True,
        ).points
        if not found or float(found[0].score) < settings().sparse_min_top_score:
            return []
        return [
            Result(book_id=p.payload["book_id"], path=p.payload["path"],
                   score=float(p.score), strategy=NAME)
            for p in found
        ]
