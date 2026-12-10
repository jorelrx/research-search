"""Capture each strategy's ranking once; replay configurations through the real search.

Each strategy is queried once per question and its full ranking kept. Every
configuration then replays those rankings through the real `SearchAcervo` —
the same fusion, the same floors, the same dedup, the same rerank — so what is
measured is the production path, not a reimplementation of it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from application.retrieval.search_acervo import SearchAcervo
from domain.retrieval.filters import Filters
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.ports import PassageHydrator, Reranker
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from domain.retrieval.strategy import RetrievalStrategy

CAPTURE_LIMIT = 150          # matches settings().strategy_limit


class Replay:
    """A strategy that returns what the capture phase already saw."""

    def __init__(self, name: str, rows: list):
        self.name = name
        self._rows = rows

    def execute(self, query, filters, limit):
        return [Result(book_id=b, path=p, score=s, strategy=self.name)
                for b, p, s in self._rows[:limit]]


class NoNeighbours:
    """Neighbour expansion costs queries and cannot change the ranking."""

    def expand(self, passages):
        return None


class CachingHydrator:
    """A hydrator that asks its inner one for each key at most once.

    A replay hydrates the same passages once per configuration; the text does
    not change between them. A key the inner hydrator did not return stays
    absent, and is not asked for again. A call the inner hydrator failed
    marks nothing: those keys are asked for again next time.
    """

    def __init__(self, inner: PassageHydrator):
        self._inner = inner
        self._asked: set[str] = set()
        self._cache: dict[str, HydratedFragment] = {}

    def hydrate(self, keys: list[str]) -> dict[str, HydratedFragment]:
        fresh = [key for key in dict.fromkeys(keys) if key not in self._asked]
        if fresh:
            self._cache.update(self._inner.hydrate(fresh))
            self._asked.update(fresh)
        return {key: self._cache[key] for key in keys if key in self._cache}


@dataclass(frozen=True)
class ReplayDefaults:
    """The search settings a replay runs under, unless a configuration overrides them."""
    weights: dict
    rrf_k: int
    strategy_limit: int
    strategy_timeout: float
    default_top: int
    rerank_candidates: int
    rerank_min_top_score: float
    sparse_min_top_score: float


def capture(questions: list[tuple[str, str]],
            strategies: list[RetrievalStrategy],
            prepare_query: Callable[[str], Query],
            limit: int = CAPTURE_LIMIT,
            on_question: Callable[[int, int, str], None] | None = None,
            ) -> dict[str, dict[str, list[list]]]:
    """Every strategy's ranking for every `(id, text)` question, as plain lists."""
    captured: dict = {}
    for index, (question_id, text) in enumerate(questions, start=1):
        if on_question is not None:
            on_question(index, len(questions), question_id)
        query = prepare_query(text)
        captured[question_id] = {
            strategy.name: [
                [r.book_id, r.path, r.score]
                for r in strategy.execute(query, Filters(), limit)
            ]
            for strategy in strategies
        }
    return captured


def replay_search(rankings: dict[str, list], strategies: Sequence[str],
                  defaults: ReplayDefaults, hydrator: PassageHydrator, *,
                  weights: dict[str, float] | None = None,
                  rrf_k: int | None = None,
                  sparse_floor: float | None = None,
                  reranker: Reranker | None = None,
                  rerank_floor: bool = True) -> SearchAcervo:
    """The real `SearchAcervo` over captured rankings.

    `sparse_floor` re-applies the floor the capture left off (it captures with
    0.0 so the ablation can see the ranking the floor would have hidden);
    `None` replays the sparse ranking unfloored.
    """
    rows = {}
    for name in strategies:
        ranking = rankings.get(name, [])
        if name == "sparse" and sparse_floor is not None:
            if not ranking or ranking[0][2] < sparse_floor:
                ranking = []
        rows[name] = ranking
    return SearchAcervo(
        strategies=[Replay(name, rows[name]) for name in strategies],
        prepare_query=lambda question: Query(text=question),
        hydrator=hydrator,
        neighborhood=NoNeighbours(),
        weights={**defaults.weights, **(weights or {})},
        rrf_k=rrf_k or defaults.rrf_k, strategy_limit=defaults.strategy_limit,
        strategy_timeout=defaults.strategy_timeout, default_top=defaults.default_top,
        reranker=reranker,
        rerank_candidates=defaults.rerank_candidates,
        rerank_min_top_score=(
            defaults.rerank_min_top_score if rerank_floor else 0.0),
    )
