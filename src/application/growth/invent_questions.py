"""Invent the questions a reader would ask and the catalogue likely misses.

One inventor call per run, from the current catalogue. Each question goes
through the real search, is recorded as `origin = invented` and judged; only
an `unserved` one becomes a gap (`gap.origin = invented`), which then follows
the normal path (diagnosis, then a book). A well served question is dropped:
no book comes in on a pure bet. A broken search (the 503 rule) is recorded as
the 503 it was and skipped: it says the acervo is unwell, not that it lacks
the answer.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from application.growth.budget import LlmBudget
from application.growth.group_gaps import GroupGaps
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from application.growth.search_and_judge import SearchAndJudge
from domain.growth.budget import BudgetExhausted
from domain.growth.ports import QuestionInventor, RelevanceJudge, SearchLog
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

_MAX_FAILURES_IN_A_ROW = 3


@dataclass
class InventQuestions:
    """`search` has the `SearchAcervo` signature and its `strategies` field."""

    search: Callable
    record: RecordSearch
    log: SearchLog
    judge_sample: JudgeSample
    group_gaps: GroupGaps
    catalogue: Callable[[], list[str]]
    _search_and_judge: SearchAndJudge = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._search_and_judge = SearchAndJudge(self.search, self.record, self.log,
                                                self.judge_sample)

    def __call__(self, inventor: QuestionInventor, judge: RelevanceJudge,
                 budget: LlmBudget, count: int, min_score: float) -> dict:
        """`BudgetExhausted` rises: the caller (`GrowBooks`) ends its stage."""
        budget.spend("inventor")
        questions = inventor.invent(self.catalogue(), count)
        counts = {"invented": len(questions), "unserved": 0, "created": 0, "assigned": 0,
                  "broken": 0, "failed": 0}
        streak = 0
        for question in questions:
            try:
                judged = self._search_and_judge(question, {"top": None}, "invented",
                                                judge, budget)
            except (BudgetExhausted, AnnotatorUnavailable, JobCancelled):
                raise
            except Exception as exc:                              # noqa: BLE001
                log.warning("invented question %r failed: %s", question[:60], exc)
                counts["failed"] += 1
                streak += 1
                if streak >= _MAX_FAILURES_IN_A_ROW:
                    raise AnnotatorUnavailable(
                        f"{_MAX_FAILURES_IN_A_ROW} invented questions in a row failed "
                        f"(last: {question[:60]!r})") from exc
                continue
            streak = 0
            if judged.broken:
                counts["broken"] += 1
                continue
            if judged.judgement is None or judged.judgement.verdict != "unserved":
                continue
            counts["unserved"] += 1
            placed = self.group_gaps.place(judged.record, min_score, origin="invented")
            counts["created" if placed == "created" else "assigned"] += 1
        return counts
