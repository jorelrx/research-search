"""Which retrieval strategies fan out, resolved from configuration.

Kept beside the container because instantiating concrete adapters is the
composition root's job. The list is configuration rather than a constant
because the right answer depends on the acervo: measured over books 11 and
1656 (docs/medicoes/2026-07-31-ablacao.txt), adding `sparse` to
`dense`+`lexical` won one cross-lingual question and lost another while
costing top-3 and MRR, so it is not in the default. An acervo whose books
share the language of its questions should turn it back on with
`STRATEGIES=dense,sparse,lexical`.
"""
from __future__ import annotations

from domain.retrieval.search_config import (
    DEFAULT_STRATEGIES,
    KNOWN_STRATEGIES,
    parse_strategy_names,
)
from domain.retrieval.strategy import RetrievalStrategy

DEFAULT = list(DEFAULT_STRATEGIES)
KNOWN = KNOWN_STRATEGIES

__all__ = ["DEFAULT", "KNOWN", "build_mind_strategies", "build_strategies",
           "parse_strategy_names"]


def build_strategies(names: list[str], sparse_floor: float | None = None
                     ) -> list[RetrievalStrategy]:
    """`sparse_floor` is handed to `SparseStrategy` as its own floor; None keeps
    the configured one. Production passes 0.0: the floor of the active search
    configuration is applied by `SearchAcervo`, the same cut the replay makes."""
    from infrastructure.persistence.postgres.repositories.lexical_strategy import (
        LexicalStrategy,
    )
    from infrastructure.persistence.qdrant.repositories.dense_strategy import DenseStrategy
    from infrastructure.persistence.qdrant.repositories.sparse_strategy import SparseStrategy

    adapters = {"dense": DenseStrategy,
                "sparse": lambda: SparseStrategy(min_top_score=sparse_floor),
                "lexical": LexicalStrategy}
    return [adapters[name]() for name in names]


def build_mind_strategies(embedding_model, concept_reader=None, search_concepts=None,
                          claim_index=None) -> list[RetrievalStrategy]:
    """The two paths through the mind, `concept` and `claim` (spec 6.3).

    Out of `KNOWN`: no `search_config` can name them, so `build_strategies`
    never builds them; the container and `tools/evaluate.py --mind` do, from
    here. Parts not handed in are built: `concept_reader` (a `ConceptReader`),
    `search_concepts` (a `SearchConcepts` over it) and `claim_index` (a
    `ClaimVectorRepository`)."""
    from application.annotation.search_concepts import SearchConcepts
    from application.retrieval.mind_strategies import ClaimStrategy, ConceptStrategy
    from infrastructure.config.settings import settings
    from infrastructure.persistence.postgres.repositories.concept_reader import (
        ConceptReader,
    )
    from infrastructure.persistence.qdrant.repositories.claim_vector_repository import (
        ClaimVectorRepository,
    )
    from infrastructure.persistence.qdrant.repositories.concept_vector_repository import (
        ConceptVectorRepository,
    )

    concept_reader = concept_reader or ConceptReader()
    if search_concepts is None:
        s = settings()
        search_concepts = SearchConcepts(
            lexicon=concept_reader, vectors=ConceptVectorRepository(embedding_model),
            embedder=embedding_model, min_score=s.concept_search_min_score,
            vector_limit=s.concept_search_vector_limit)
    return [ConceptStrategy(find_concepts=search_concepts,
                            positions=concept_reader.positions),
            ClaimStrategy(claim_index or ClaimVectorRepository())]
