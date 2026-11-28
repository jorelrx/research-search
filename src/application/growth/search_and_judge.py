"""The growth loop's own searches: when one is broken, and search -> record -> judge.

`search_is_broken` is the single statement, inside application/growth, of the
`GET /search` 503 contract: every configured strategy warned and no passage
came back. That says the acervo is unwell, not that it lacks the answer, so a
broken search never becomes evidence about a gap.

`SearchAndJudge` is the sequence the cycle runs for a question it asks itself
(a rerun that checks a gap, an invented question): search, record with the
caller's origin, read the record back, judge it, store the verdict.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sized
from dataclasses import dataclass

from application.growth.budget import LlmBudget
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from domain.growth.ports import RelevanceJudge, SearchLog
from domain.growth.records import Judgement, SearchRecord
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage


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
        started = time.perf_counter()
        passages, _candidates, warnings = self.search(question, Filters(), top=None)
        took_ms = int((time.perf_counter() - started) * 1000)
        broken = search_is_broken(passages, warnings, self.search.strategies)
        search_id = self.record(question, params, passages, took_ms,
                                503 if broken else 200, origin=origin)
        if broken or search_id is None:
            return JudgedSearch(passages, broken, search_id, None, None)
        recorded = self.log.get(search_id)
        if recorded is None:
            return JudgedSearch(passages, False, search_id, None, None)
        judgement = self.judge_sample.judge_one(judge, recorded, budget)
        self.log.add_judgement(judgement)
        return JudgedSearch(passages, False, search_id, recorded, judgement)
