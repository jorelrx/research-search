"""Entity-graph retrieval. Multi-hop: entity -> relation -> source fragments.

Deterministic entry, no LLM: matches question n-grams against
Entity.canonical_name/aliases; on failure, dense-vector similarity of each
N-GRAM against the `entities` collection (>0.92). Knows nothing about the
other strategies, nor whether the Entity came from free extraction or the LLM.
"""
from __future__ import annotations

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.persistence.legacy_names import graph_label as L
from infrastructure.persistence.legacy_names import graph_property as P
from infrastructure.persistence.legacy_names import graph_relationship as R
from infrastructure.persistence.neo4j.driver import driver
from infrastructure.persistence.qdrant.client import client
from shared.utils.text import slug

NAME = "graph"
_SIMILARITY_THRESHOLD = 0.92
_MAX_CANDIDATES = 8


class GraphStrategy:
    """Implements domain.retrieval.strategy.RetrievalStrategy."""

    name = NAME

    def __init__(self, embedding_model: BgeM3 | None = None):
        self._embedding_model = embedding_model or BgeM3()

    def execute(self, query: Query, filters: Filters, limit: int = 60) -> list[Result]:
        key = self._match_by_name(query.ngrams) or self._match_by_similarity(query.ngrams)
        if not key:
            return []

        with driver().session() as session:
            rows = session.run(
                f"MATCH (e:{L('Entity')} {{{P('key')}: $key}})"
                f"<-[m:{R('MENTIONS')}]-(f:{L('Fragment')}) "
                f"RETURN f.{P('book_id')} AS book_id, f.{P('path')} AS path, "
                f"       m.{P('weight')} AS weight "
                f"UNION "
                f"MATCH (e:{L('Entity')} {{{P('key')}: $key}})"
                f"-[:{R('RELATES')}]-(:{L('Entity')})<-[m:{R('MENTIONS')}]-(f:{L('Fragment')}) "
                f"RETURN f.{P('book_id')} AS book_id, f.{P('path')} AS path, "
                f"       m.{P('weight')} AS weight",
                key=key,
            ).data()

        if filters.books:
            rows = [r for r in rows if r["book_id"] in filters.books]
        rows.sort(key=lambda r: r["weight"] or 0.0, reverse=True)

        return [
            Result(book_id=r["book_id"], path=r["path"],
                   score=float(r["weight"] or 0.5), strategy=NAME)
            for r in rows[:limit]
        ]

    def _match_by_name(self, ngrams: list[str]) -> str | None:
        """Compares normalised n-grams against canonical_name/aliases.

        `Entity.key` is already `"entidade:" + slug(name)` (see
        `application.knowledge.resolve_entity.ResolveEntity`) — but
        `canonical_name`/`aliases` stored on the node (`Consolidate`) are raw
        text, not normalised. Cypher has no native `strip_accents`/Unicode
        fold without APOC, so the comparison happens here, in Python, with
        the same `slug()` used at write time. The acervo is small — bringing
        every entity per query is affordable.
        """
        normalised = {slug(n) for n in ngrams if n}
        if not normalised:
            return None
        with driver().session() as session:
            entities = session.run(
                f"MATCH (e:{L('Entity')}) "
                f"RETURN e.{P('key')} AS key, e.{P('canonical_name')} AS canonical_name, "
                f"       coalesce(e.{P('aliases')}, []) AS aliases"
            ).data()
        for entity in entities:
            names = [entity["canonical_name"], *entity["aliases"]]
            if any(name and slug(name) in normalised for name in names):
                return entity["key"]
        return None

    def _match_by_similarity(self, ngrams: list[str]) -> str | None:
        """Last resort: n-gram ~ entity name, by dense vector.

        Compares EACH N-GRAM against the `entities` collection — never the
        whole question. Points in `entities` hold the vector of an isolated
        NAME (`ResolveEntity` saves `encode_query(name)`), and BGE-M3 does
        not produce >0.92 similarity between a full question and a bare
        name: encoding the whole question left this fallback as dead code
        and still spent a redundant forward pass (the whole-question vector
        already exists, computed in `PrepareQuery`).

        Candidates go from the longest n-gram to the shortest — a longer
        n-gram is a more specific name, and "republic of plato" should beat
        "plato". All are encoded in a single batch, to fit the strategy
        timeout.
        """
        candidates = sorted({n.strip() for n in ngrams if n and n.strip()},
                             key=lambda n: (-len(n.split()), n))[:_MAX_CANDIDATES]
        if not candidates:
            return None
        dense_vectors, _ = self._embedding_model.encode_documents(candidates)
        for dense in dense_vectors:
            found = client().query_points(
                collection_name=settings().entities_collection, query=dense, using="dense",
                limit=1, with_payload=True,
            ).points
            if found and found[0].score > _SIMILARITY_THRESHOLD:
                return found[0].payload["key"]
        return None
