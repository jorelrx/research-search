"""Use case: question -> Query. One BGE-M3 forward pass produces dense and sparse at once."""
from __future__ import annotations

from dataclasses import dataclass

from domain.embeddings.ports import EmbeddingModel
from domain.retrieval.query import Query, ngrams


@dataclass
class PrepareQuery:
    embedding_model: EmbeddingModel

    def __call__(self, question: str) -> Query:
        dense, sparse = self.embedding_model.encode_query(question)
        return Query(text=question, dense=dense, sparse=sparse, ngrams=ngrams(question))
