"""The growth loop's own searches: when one is broken, and search -> record -> judge.

`search_is_broken` is the single statement, inside application/growth, of the
`GET /search` 503 contract: every configured strategy warned and no passage
came back. That says the acervo is unwell, not that it lacks the answer, so a
broken search never becomes evidence about a gap.

`SearchAndJudge` is the sequence the cycle runs for a question it asks itself
(a rerun that checks a gap, an invented question): search, record with the
caller's origin, read the record back, judge it, store the verdict.
`judge_passages` is the same sequence without the search, for passages the
caller already holds (the tune run's unjudged passages of its best candidate).
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sized
from dataclasses import dataclass
from typing import Protocol

from application.growth.budget import LlmBudget
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from domain.growth.ports import RelevanceJudge, SearchLog
from domain.growth.records import Judgement, SearchRecord
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage


class ResolvedSearch(Protocol):
    """A search with nothing left to resolve: `SearchAcervo.resolve()`'s result,
    or a test fake. `strategies` are the ones a call runs, which is what the
    503 rule counts; `config_version` (optional) is what a record carries."""

    strategies: Sized

    def __call__(self, question: str, filters: Filters, top: int | None = None
                 ) -> tuple[list[Passage], int, list[str]]: ...


def resolved_search(search: Callable) -> ResolvedSearch:
    """The search under the active configuration: `search.resolve()` when it
    has one (a `SearchAcervo`), else the object itself (the tests' fakes).

    Resolve once per question and use the result for everything about it, so
    the search, the 503 rule (its `strategies`) and the recorded
    `config_version` all speak of the same configuration."""
    resolve = getattr(search, "resolve", None)
    return resolve() if resolve is not None else search


def search_is_broken(passages: list, warnings: list[str], strategies: Sized) -> bool:
    """Every configured strategy warned and nothing came back (the 503 rule)."""
    return bool(not passages and warnings and len(warnings) >= len(strategies))


@dataclass(frozen=True)
class JudgedSearch:
    passages: list[Passage]
    # True: recorded with status 503, never judged.
    broken: bool
    # None when the search could not be recorded (then it is not judged either).
    search_id: int | None
    # The record as read back from the log; None when broken, unrecorded or not found.
    record: SearchRecord | None
    judgement: Judgement | None


@dataclass
class SearchAndJudge:
    """`search` has the `SearchAcervo` signature and its `strategies` field."""

    search: Callable
    record: RecordSearch
    log: SearchLog
    judge_sample: JudgeSample

    def __call__(self, question: str, params: dict, origin: str,
                 judge: RelevanceJudge, budget: LlmBudget) -> JudgedSearch:
        """Search with no filter and the default top, as `params` records it.

        Judge failures propagate, `BudgetExhausted` included, after the search
        was recorded: the caller decides what an unjudged question means.
        """
        search = resolved_search(self.search)
        started = time.perf_counter()
        passages, _candidates, warnings = search(question, Filters(), top=None)
        took_ms = int((time.perf_counter() - started) * 1000)
        config_version = getattr(search, "config_version", None)
        if search_is_broken(passages, warnings, search.strategies):
            search_id = self.record(question, params, passages, took_ms, 503,
                                    origin=origin, config_version=config_version)
            return JudgedSearch(passages, True, search_id, None, None)
        return self.judge_passages(question, params, origin, passages, judge, budget,
                                   took_ms=took_ms, config_version=config_version)

    def judge_passages(self, question: str, params: dict, origin: str,
                       passages: list[Passage], judge: RelevanceJudge, budget: LlmBudget,
                       *, took_ms: int = 0, config_version: int | None = None
                       ) -> JudgedSearch:
        """Record `passages` as an answered search (status 200) and judge them,
        without searching: the caller already holds the passages to judge.

        The same failure rules as `__call__`: unrecorded is not judged, and
        judge failures propagate after the record.
        """
        search_id = self.record(question, params, passages, took_ms, 200, origin=origin,
                                config_version=config_version)
        if search_id is None:
            return JudgedSearch(passages, False, None, None, None)
        recorded = self.log.get(search_id)
        if recorded is None:
            return JudgedSearch(passages, False, search_id, None, None)
        judgement = self.judge_sample.judge_one(judge, recorded, budget)
        self.log.add_judgement(judgement)
        return JudgedSearch(passages, False, search_id, recorded, judgement)
