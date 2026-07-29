"""Use case: question -> passages. Deterministic fan-out across strategies, fused by RRF.

Graceful degradation: a strategy that times out or fails returns an empty
list and the search continues with the others. Only fails outright if all of
them fail.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StrategyTimeout
from dataclasses import dataclass

from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage
from domain.retrieval.ports import PassageHydrator
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from domain.retrieval.rrf import fuse
from domain.retrieval.strategy import RetrievalStrategy
from .neighborhood import Neighborhood
from .prepare_query import PrepareQuery


@dataclass
class SearchAcervo:
    strategies: list[RetrievalStrategy]
    prepare_query: PrepareQuery
    hydrator: PassageHydrator
    neighborhood: Neighborhood
    weights: dict[str, float]
    rrf_k: int
    strategy_limit: int
    strategy_timeout: float
    default_top: int

    def __call__(self, question: str, filters: Filters, top: int | None = None
                  ) -> tuple[list[Passage], int, list[str]]:
        """Returns (passages, number of candidates considered, warnings)."""
        top = top or self.default_top
        query = self.prepare_query(question)
        lists, warnings = self._run_strategies(query, filters)

        fused = fuse(lists, self.weights, self.rrf_k, cutoff=max(top * 4, 40))
        candidates = len({r.key for results in lists.values() for r in results})

        hydrated = self.hydrator.hydrate([key for key, _, _ in fused])

        passages: list[Passage] = []
        works_seen: set[str] = set()
        for key, score, detail in fused:
            if key not in hydrated:
                continue
            match = hydrated[key]
            fragment = match.fragment
            # collapse by work: keep the first (best) occurrence of each work+excerpt
            signature = f"{fragment.work_key}|{fragment.text[:120]}"
            if signature in works_seen:
                continue
            works_seen.add(signature)
            passages.append(Passage(
                fragment=fragment, score=score,
                strategies=sorted(detail.keys()), scores_by_strategy=detail,
                book_title=match.book_title, author_names=match.author_names,
                url=f"{match.url}#{fragment.anchor}" if fragment.anchor else match.url,
            ))
            if len(passages) >= top:
                break
        self.neighborhood.expand(passages)
        return passages, candidates, warnings

    def _run_strategies(self, query: Query, filters: Filters
                         ) -> tuple[dict[str, list[Result]], list[str]]:
        lists: dict[str, list[Result]] = {}
        warnings: list[str] = []
        with ThreadPoolExecutor(max_workers=len(self.strategies)) as executor:
            tasks = {
                strategy.name: executor.submit(
                    strategy.execute, query, filters, self.strategy_limit)
                for strategy in self.strategies
            }
            for name, task in tasks.items():
                try:
                    lists[name] = task.result(timeout=self.strategy_timeout)
                except StrategyTimeout:
                    lists[name] = []
                    warnings.append(f"{name}: timed out")
                except Exception as error:                             # noqa: BLE001
                    lists[name] = []
                    warnings.append(f"{name}: {error}")
        return lists, warnings
