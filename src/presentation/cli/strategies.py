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

from domain.retrieval.strategy import RetrievalStrategy

DEFAULT = ["dense", "lexical"]
KNOWN = ("dense", "sparse", "lexical")


def parse_strategy_names(configured: str) -> list[str]:
    """Reads the configured list, refusing names it cannot build."""
    names: list[str] = []
    for raw in configured.split(","):
        name = raw.strip().lower()
        if not name or name in names:
            continue
        if name not in KNOWN:
            raise ValueError(
                f"unknown retrieval strategy {name!r} — known: {', '.join(KNOWN)}")
        names.append(name)
    return names or list(DEFAULT)


def build_strategies(names: list[str]) -> list[RetrievalStrategy]:
    from infrastructure.persistence.postgres.repositories.lexical_strategy import (
        LexicalStrategy,
    )
    from infrastructure.persistence.qdrant.repositories.dense_strategy import DenseStrategy
    from infrastructure.persistence.qdrant.repositories.sparse_strategy import SparseStrategy

    adapters = {"dense": DenseStrategy, "sparse": SparseStrategy,
                "lexical": LexicalStrategy}
    return [adapters[name]() for name in names]
