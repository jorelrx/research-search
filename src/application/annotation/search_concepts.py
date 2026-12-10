"""Use case: find concepts by a word, in English or Portuguese, or by sense.

Three layers, no generative model (D1): the literal one (`ConceptLexicon`:
label in either language, a label merged into the concept, an alias, and
their prefixes) and the label vectors (`ConceptVectorIndex`) the concept
resolution keeps in `concepts_<version>`. Encoding the query with the
embedding model is allowed at read time, as `/search` does.

The vector index is only synchronised inside `ResolveConcepts`, so some of its
points name concepts merged or deleted since: each page of neighbours is
mapped through `canonical_many` (a merged id becomes its survivor, an id with
no trace is dropped) and paging continues until `vector_limit` live concepts
are in hand. When the vector side fails the search answers from the literal
layer alone, with a warning.
"""
from __future__ import annotations

from domain.annotation.anchor import concept_key
from domain.annotation.concept_search import (
    ConceptHit, EmptyConceptQuery, best_per_concept, ordered,
)
from domain.annotation.ports import ConceptLexicon, ConceptVectorIndex
from domain.embeddings.ports import EmbeddingModel


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text.splitlines()[0]


class SearchConcepts:
    def __init__(self, lexicon: ConceptLexicon, vectors: ConceptVectorIndex,
                 embedder: EmbeddingModel, min_score: float, vector_limit: int,
                 max_pages: int = 5) -> None:
        self.lexicon = lexicon
        self.vectors = vectors
        self.embedder = embedder
        self.min_score = min_score
        self.vector_limit = vector_limit
        self.max_pages = max_pages

    def __call__(self, q: str, limit: int, dense: list[float] | None = None
                 ) -> tuple[list[dict], list[str]]:
        """`dense` is the question's vector when the caller already encoded
        it (the `concept` retrieval path reuses `Query.dense`); None encodes it."""
        key = concept_key(q)
        if not key:
            raise EmptyConceptQuery(q)
        hits = list(self.lexicon.lexical(key, limit))
        warnings: list[str] = []
        try:
            hits += self._vector_hits(q.strip(), dense)
        except Exception as exc:                                  # noqa: BLE001
            warnings.append(f"concepts: vector search unavailable: {_first_line(exc)}")
        best = best_per_concept(hits)
        fields = self.lexicon.concepts(list(best))
        best = {cid: hit for cid, hit in best.items() if cid in fields}
        stats = {cid: (f["books"], f["claims"]) for cid, f in fields.items()}
        return [{**fields[h.concept_id], "match": h.match, "score": h.score}
                for h in ordered(best, stats)[:limit]], warnings

    def _vector_hits(self, text: str, dense: list[float] | None) -> list[ConceptHit]:
        if not dense:
            dense, _sparse = self.embedder.encode_query(text)
        found: dict[int, float] = {}
        for page in range(self.max_pages):
            points = self.vectors.nearest(dense, self.vector_limit, self.min_score,
                                          page * self.vector_limit)
            canonical = self.lexicon.canonical_many([pid for pid, _ in points])
            for pid, score in points:
                cid = canonical.get(pid)
                if cid is not None and score > found.get(cid, float("-inf")):
                    found[cid] = score
            if len(found) >= self.vector_limit or len(points) < self.vector_limit:
                break
        return [ConceptHit(cid, "vector", score) for cid, score in found.items()]
