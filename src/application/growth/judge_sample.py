"""Judge a sample of the day's searches and store the verdicts."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from application.growth.budget import LlmBudget
from domain.growth.budget import BudgetExhausted
from domain.growth.ports import PassageReader, RelevanceJudge, SearchLog
from domain.growth.records import Judgement, PassageToJudge, SearchRecord
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

_MAX_FAILURES_IN_A_ROW = 3


@dataclass
class JudgeSample:
    """Never opens a stage: the cycle that calls it owns the numbering."""

    log: SearchLog
    passages: PassageReader
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, judge: RelevanceJudge, limit: int, since: datetime,
                 budget: LlmBudget | None = None) -> dict:
        records = self.log.to_judge(limit, judge.prompt_version, since)
        self.progress.set_total(len(records))
        counts = {"judged": 0, "failed": 0, "served": 0, "partial": 0, "unserved": 0}
        streak = 0
        for record in records:
            self.progress.detail(record.question[:60])
            try:
                judgement = self.judge_one(judge, record, budget)
            except BudgetExhausted:
                counts["budget_exhausted"] = True
                break
            except (AnnotatorUnavailable, JobCancelled):
                raise
            except Exception as exc:
                log.warning("judging search %s failed: %s", record.id, exc)
                counts["failed"] += 1
                streak += 1
                if streak >= _MAX_FAILURES_IN_A_ROW:
                    raise AnnotatorUnavailable(
                        f"{_MAX_FAILURES_IN_A_ROW} searches in a row failed to judge "
                        f"(last: search {record.id})") from exc
            else:
                streak = 0
                self.log.add_judgement(judgement)
                counts["judged"] += 1
                counts[judgement.verdict] = counts.get(judgement.verdict, 0) + 1
            self.progress.advance()
        return counts

    def judge_one(self, judge: RelevanceJudge, record: SearchRecord,
                  budget: LlmBudget | None = None) -> Judgement:
        """Judge one search; `BudgetExhausted` rises before any model call."""
        to_judge: list[PassageToJudge] = []
        for hit in record.hits:
            text = self.passages.text_of(hit.book_id, hit.path)
            if text is not None:
                to_judge.append(PassageToJudge(hit.book_id, hit.path, hit.book_title, text))
        if not to_judge:
            return Judgement(record.id, "unserved", {}, judge.prompt_version, "rule", "")
        if budget is not None:
            budget.spend("judge")
        verdict, per_passage = judge.judge(record.question, to_judge)
        # Read after the call: the judge resolves its chat model lazily.
        return Judgement(record.id, verdict, per_passage, judge.prompt_version,
                         judge.provider, judge.model)
