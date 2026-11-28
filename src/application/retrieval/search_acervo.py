"""Use case: question -> passages. Deterministic fan-out across strategies, fused by RRF.

Graceful degradation: a strategy that times out or fails returns an empty
list and the search continues with the others. Only fails outright if all of
them fail.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
import threading
import time

from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage
from domain.retrieval.ports import PassageHydrator, Reranker, SearchConfigSource
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from domain.retrieval.rrf import fuse
from domain.retrieval.strategy import RetrievalStrategy
from .neighborhood import Neighborhood
from .prepare_query import PrepareQuery

# Admission bounds running AND queued work across requests. A slot belongs to
# the callable until it actually exits, not to the request waiting for it.
_STRATEGY_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="retrieval")
_STRATEGY_SLOTS = threading.BoundedSemaphore(8)


def _execute_strategy(strategy, query, filters, limit, deadline, slots):
    try:
        if time.monotonic() >= deadline:
            raise TimeoutError("timed out")
        return strategy.execute(query, filters, limit)
    finally:
        slots.release()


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
    # Optional last stage: a cross-encoder reorders a shortlist. It has to see
    # more candidates than the reader gets, so the promotion of a passage the
    # fusion buried is possible at all.
    reranker: Reranker | None = None
    rerank_candidates: int = 16
    # A cross-encoder that finds nothing relevant still returns an order, and
    # that order is noise. Below this top score its ranking is not trusted —
    # the same guard the sparse strategy applies to its own.
    rerank_min_top_score: float = 0.05
    # The active search configuration (`search_config`). With one, every call
    # first resolves it into a plain search; `resolve()` is how a caller that
    # needs the strategies that ran (the 503 rule) or the version gets them.
    config: SearchConfigSource | None = None
    # Builds the adapters a configuration names; without one the strategies stay.
    strategy_factory: Callable[[tuple[str, ...]], list[RetrievalStrategy]] | None = None
    # A `sparse` ranking whose best score falls below this is dropped whole:
    # RRF reads positions, so a near-zero ranking would vote at full weight.
    # None leaves the list alone (the floor may still live in the adapter).
    sparse_floor: float | None = None
    # The `search_config` version this search runs under; None when unversioned.
    config_version: int | None = None

    def resolve(self) -> "SearchAcervo":
        """This search under the active configuration, with no config left to read."""
        if self.config is None:
            return self
        params, version = self.config.current()
        strategies = (self.strategy_factory(params.strategies)
                      if self.strategy_factory is not None else self.strategies)
        return replace(self, config=None, strategies=strategies,
                       weights=params.weight_map(), rrf_k=params.rrf_k,
                       sparse_floor=params.sparse_min_top_score,
                       rerank_candidates=params.rerank_candidates,
                       config_version=version)

    def __call__(self, question: str, filters: Filters, top: int | None = None
                  ) -> tuple[list[Passage], int, list[str]]:
        """Returns (passages, number of candidates considered, warnings)."""
        if self.config is not None:
            return self.resolve()(question, filters, top)
        top = top or self.default_top
        query = self.prepare_query(question)
        lists, warnings = self._run_strategies(query, filters)
        sparse = lists.get("sparse")
        if self.sparse_floor is not None and sparse and sparse[0].score < self.sparse_floor:
            lists["sparse"] = []

        fused = fuse(lists, self.weights, self.rrf_k, cutoff=max(top * 4, 40))
        candidates = len({r.key for results in lists.values() for r in results})

        hydrated = self.hydrator.hydrate([key for key, _, _ in fused])

        # Hydrate deeper than the reader asked for when a reranker will run:
        # it can only promote what it was given.
        wanted = max(top, self.rerank_candidates) if self.reranker else top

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
            if len(passages) >= wanted:
                break

        if self.reranker is not None:
            passages = self._rerank(query.text, passages, warnings)
        passages = passages[:top]

        self.neighborhood.expand(passages)
        return passages, candidates, warnings

    def _rerank(self, question: str, passages: list[Passage],
                 warnings: list[str]) -> list[Passage]:
        """Reorders by cross-encoder score. A failure keeps the fused order."""
        if not passages:
            return passages
        try:
            scores = self.reranker.score(question, [p.fragment.text for p in passages])
        except Exception as error:                                 # noqa: BLE001
            warnings.append(f"rerank: {error}")
            return passages
        if len(scores) != len(passages):
            warnings.append(
                f"rerank: got {len(scores)} scores for {len(passages)} passages")
            return passages
        for passage, score in zip(passages, scores):
            passage.rerank_score = float(score)
        # The scores stay on the passages either way: suppressing the reorder
        # is a judgement, and --explain should still show what drove it.
        if max(scores) < self.rerank_min_top_score:
            warnings.append(
                f"rerank: every score below {self.rerank_min_top_score} — "
                "keeping the fused order")
            return passages
        return sorted(passages, key=lambda p: p.rerank_score, reverse=True)

    def _run_strategies(self, query: Query, filters: Filters
                         ) -> tuple[dict[str, list[Result]], list[str]]:
        lists: dict[str, list[Result]] = {}
        warnings: list[str] = []
        deadline = time.monotonic() + self.strategy_timeout
        tasks = {}
        for strategy in self.strategies:
            slots = _STRATEGY_SLOTS
            if not slots.acquire(blocking=False):
                lists[strategy.name] = []
                warnings.append(f"{strategy.name}: capacity exhausted")
                continue
            try:
                tasks[strategy.name] = _STRATEGY_EXECUTOR.submit(
                    _execute_strategy, strategy, query, filters,
                    self.strategy_limit, deadline, slots)
            except Exception as error:
                slots.release()
                lists[strategy.name] = []
                warnings.append(f"{strategy.name}: {error}")
        done, _ = wait(tasks.values(), timeout=max(0.0, deadline - time.monotonic()))
        for name, task in tasks.items():
            if task not in done:
                lists[name] = []
                warnings.append(f"{name}: timed out")
                continue
            try:
                lists[name] = task.result()
            except Exception as error:                                 # noqa: BLE001
                lists[name] = []
                warnings.append(f"{name}: {error}")
        return lists, warnings
