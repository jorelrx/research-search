"""Did the book close its gap? Rerun the gap's questions and judge them again.

A question whose client said `useful` counts as served without a rerun. Every
other one is searched again, recorded as `origin = rerun` (params point at the
original search with `of`), judged, and its verdict stored, so Fase 3 can read
the before and after. The loop stops as soon as `closure_outcome` decides.

`deferred` means "check again next cycle": the budget ran out, a rerun was
broken (the 503 rule: the acervo is unwell, which says nothing about the gap),
or too few questions got a verdict to decide. The attempt then stays unchecked
(`GrowthBooks.check_attempt` with `deferred`). Only the broken rerun and the
missing verdicts count toward `deferred_out`; budget and quota never do.

Without an attempt (`attempt_id=None`: the tune stage rechecking a gap after
a new search configuration) nothing is recorded on any attempt, in no branch.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from application.growth.budget import LlmBudget
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from application.growth.search_and_judge import SearchAndJudge
from domain.growth.budget import BudgetExhausted
from domain.growth.gaps import closure_outcome
from domain.growth.ports import GapStore, GrowthBooks, RelevanceJudge, SearchLog
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)


@dataclass
class CheckGap:
    gaps: GapStore
    books: GrowthBooks
    search: Callable
    record: RecordSearch
    log: SearchLog
    judge_sample: JudgeSample
    _search_and_judge: SearchAndJudge = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._search_and_judge = SearchAndJudge(self.search, self.record, self.log,
                                                self.judge_sample)

    def __call__(self, gap_id: int, judge: RelevanceJudge, budget: LlmBudget,
                 attempt_id: int | None) -> dict:
        questions = self.gaps.questions(gap_id)
        total = len(questions)
        served = sum(1 for q in questions if q.feedback == "useful")
        unserved = judged = 0
        outcome = closure_outcome(served, unserved, total)
        broken = exhausted = False
        to_rerun = [q.record for q in questions if q.feedback != "useful"]
        try:
            for original in to_rerun:
                if outcome is not None:
                    break
                params = {"top": None, "gap_id": gap_id, "attempt_id": attempt_id,
                          "of": original.id}
                try:
                    rerun = self._search_and_judge(original.question, params, "rerun",
                                                   judge, budget)
                except BudgetExhausted:
                    exhausted = True
                    break
                except (AnnotatorUnavailable, JobCancelled):
                    raise
                except Exception as exc:                          # noqa: BLE001
                    log.warning("rerun of search %s for gap %s failed: %s",
                                original.id, gap_id, exc)
                    continue
                if rerun.broken:
                    broken = True
                    break
                if rerun.judgement is None:
                    continue
                judged += 1
                if rerun.judgement.verdict == "served":
                    served += 1
                else:
                    unserved += 1
                outcome = closure_outcome(served, unserved, total)
        except (AnnotatorUnavailable, JobCancelled):
            if attempt_id is not None:
                self.books.check_attempt(attempt_id, "deferred", served, total,
                                         count_deferral=False)
            raise
        if broken or outcome is None:
            outcome = "deferred"
        if outcome == "closed":
            self.gaps.set_state(gap_id, "closed")
        if attempt_id is not None:
            self.books.check_attempt(attempt_id, outcome, served, total,
                                     count_deferral=not exhausted)
        out = {"outcome": outcome, "served": served, "total": total, "judged": judged}
        if exhausted:
            out["budget_exhausted"] = True
        return out

    def settle(self, gap_id: int, book_attempts: int, max_book_attempts: int) -> str:
        """What an open gap becomes after a book did not close it.

        Below `max_book_attempts`: `open`, the next book may close it. At the
        limit: `stuck` only once a search tune has run for the gap
        (`tune_attempts >= 1`); before that it stays `open`, waiting for the
        tune stage (T5), which settles it after the tune.
        """
        if book_attempts >= max_book_attempts and self.gaps.tune_attempts(gap_id) >= 1:
            self.gaps.set_state(gap_id, "stuck")
            return "stuck"
        return "open"
