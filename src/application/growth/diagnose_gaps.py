"""Diagnose each open gap as `missing` (the acervo lacks it) or `misranked`.

For each question of a gap, a wide pool of passages the original search did
not show (its first `ORIGINAL_TOP` hits) is judged: the fused ranking cut at
`WIDE_FUSED_TOP`, then each book's own ranking cut at `WIDE_PER_BOOK_TOP`. One
passage judged `relevant` means the acervo had the answer and the search buried
it: `misranked`. None after every question asked: `missing`, and only those
enter the book queue (`GapStore.queue`). A `misranked` gap stays `diagnosed`
and out of that queue: the retrieval tuning of Fase 3 consumes it.

Writes nothing to `search_log` (R4): these searches are a probe, not traffic,
so they hold no `search_id` and their verdicts are kept in the gap's evidence.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from application.growth.budget import LlmBudget
from application.growth.search_and_judge import search_is_broken
from domain.growth.budget import BudgetExhausted
from domain.growth.gaps import GapSummary, wide_pool
from domain.growth.ports import GapStore, RelevanceJudge
from domain.growth.records import PassageToJudge, passage_key
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

ORIGINAL_TOP = 8
WIDE_FUSED_TOP = 50
WIDE_PER_BOOK_TOP = 8
MAX_JUDGED_PASSAGES = 24

_MAX_FAILURES_IN_A_ROW = 3


class _BrokenSearch(Exception):
    """Every strategy warned: the acervo is unwell, so this gap waits a cycle."""


@dataclass
class DiagnoseGaps:
    """Never opens a stage: the cycle that calls it owns the numbering."""

    gaps: GapStore
    search: Callable
    book_ids: Callable[[], list[int]]
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, judge: RelevanceJudge, budget: LlmBudget, max_questions: int) -> dict:
        gaps = self.gaps.to_diagnose()
        self.progress.set_total(len(gaps))
        counts: dict = {"diagnosed": 0, "missing": 0, "misranked": 0, "failed": 0}
        streak = 0
        books = self.book_ids()
        for gap in gaps:
            self.progress.detail(gap.label[:60])
            try:
                diagnosis, evidence = self._diagnose(gap, judge, budget, max_questions, books)
            except BudgetExhausted:
                counts["budget_exhausted"] = True
                break
            except (AnnotatorUnavailable, JobCancelled):
                raise
            except _BrokenSearch as exc:
                log.warning("gap %s left open: %s", gap.id, exc)
                counts["failed"] += 1
            except Exception as exc:                              # noqa: BLE001
                log.warning("diagnosing gap %s failed: %s", gap.id, exc)
                counts["failed"] += 1
                streak += 1
                if streak >= _MAX_FAILURES_IN_A_ROW:
                    raise AnnotatorUnavailable(
                        f"{_MAX_FAILURES_IN_A_ROW} gaps in a row failed to diagnose "
                        f"(last: gap {gap.id})") from exc
            else:
                streak = 0
                self.gaps.set_diagnosis(gap.id, diagnosis, evidence)
                counts["diagnosed"] += 1
                counts[diagnosis] += 1
            self.progress.advance()
        return counts

    def _diagnose(self, gap: GapSummary, judge: RelevanceJudge, budget: LlmBudget,
                  max_questions: int, books: list[int]) -> tuple[str, dict]:
        judged: list[int] = []
        for item in self.gaps.questions(gap.id)[:max_questions]:
            record = item.record
            hits = sorted(record.hits, key=lambda h: h.rank)[:ORIGINAL_TOP]
            original = [(h.book_id, h.path) for h in hits]
            found: dict[tuple[int, str], Passage] = {}
            fused = self._keys(record.question, Filters(), WIDE_FUSED_TOP, found)
            per_book = [self._keys(record.question, Filters(books=[b]), WIDE_PER_BOOK_TOP, found)
                        for b in books]
            pool = wide_pool(original, fused, per_book, MAX_JUDGED_PASSAGES)
            if not pool:
                continue
            to_judge = [PassageToJudge(b, p, found[(b, p)].book_title, found[(b, p)].fragment.text)
                        for b, p in pool]
            budget.spend("judge")
            _verdict, per_passage = judge.judge(record.question, to_judge)
            judged.append(record.id)
            relevant = [passage_key(b, p) for b, p in pool
                        if per_passage.get(passage_key(b, p)) == "relevant"]
            if relevant:
                return "misranked", {"relevant": relevant, "questions": judged}
        return "missing", {"relevant": [], "questions": judged}

    def _keys(self, question: str, filters: Filters, top: int,
              found: dict[tuple[int, str], Passage]) -> list[tuple[int, str]]:
        passages, _candidates, warnings = self.search(question, filters, top=top)
        if search_is_broken(passages, warnings, self.search.strategies):
            raise _BrokenSearch(f"every strategy warned: {'; '.join(warnings)}")
        keys = []
        for p in passages:
            key = (p.fragment.book_id, p.fragment.path)
            found.setdefault(key, p)
            keys.append(key)
        return keys
