"""Improvement proposals: what the growth loop could not fix by itself.

`collect` writes, without any LLM, one row per `stuck` gap and one per book the
coverage gate refused (one per `(book_id, kind)`); `draft` has the writer turn
the oldest undrafted rows into a diagnosis and a suggestion, within the cycle's
budget; `decide` stores a person's verdict. Every row written is mirrored to
markdown, and the mirror never fails the caller: the table is the record, the
file only a reading copy.

A row whose draft failed (the writer refused, quota, the budget ran out) stays
`drafted=false` and is drafted again next cycle; one the writer refused is
counted (`draft_failures`) and waits behind the rows that never failed, so a
few undraftable rows cannot hold the head of the queue for ever. Nothing here opens a stage:
the cycle that calls it owns the numbering, so drafts report with
`detail`/`advance` only.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from application.growth.budget import LlmBudget
from domain.growth.budget import BudgetExhausted
from domain.growth.improvements import (KIND_FILES, Improvement, from_coverage_refusal,
                                        from_stuck_gap)
from domain.growth.ports import GapStore, GrowthBooks, ImprovementMirror, ImprovementStore, \
    ImprovementWriter
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

MAX_DRAFTS_PER_CYCLE = 10

_MAX_FAILURES_IN_A_ROW = 3


@dataclass
class ProposeImprovements:
    gaps: GapStore
    books: GrowthBooks
    store: ImprovementStore
    mirror: ImprovementMirror
    progress: ProgressReporter = field(default_factory=NullProgress)

    def collect(self) -> list[Improvement]:
        """The rows written now, stuck gaps first (by gap id), then coverage
        refusals (by attempt id). One source failing is logged and skipped:
        a read that failed for one gap does not cost the others theirs."""
        added: list[Improvement] = []
        for row in (*self._from_stuck_gaps(), *self._from_coverage_refusals()):
            added.append(row)
            self._mirror(row)
        return added

    def draft(self, writer: ImprovementWriter, budget: LlmBudget,
              limit: int = MAX_DRAFTS_PER_CYCLE) -> dict:
        """`{"drafted": [Improvement], "failed": n}`, plus `"budget_exhausted": True`.

        A draft that fails other than by quota (a malformed reply) counts in
        `failed` and in the row's `draft_failures`, so `undrafted` serves it
        after the rows that never failed; `_MAX_FAILURES_IN_A_ROW` of them in
        a row end the drafting quietly (logged), never the cycle. Only
        `AnnotatorUnavailable` (quota, auth) rises, with `partial` set to the
        result so far: the rows drafted before it are already stored and
        mirrored, the one at hand stays undrafted, so a caller can catch it
        around this call and still report what was done."""
        out: dict = {"drafted": [], "failed": 0}
        streak = 0
        for imp in self.store.undrafted(limit):
            self.progress.detail(imp.title[:60])
            try:
                budget.spend("writer")
            except BudgetExhausted:
                out["budget_exhausted"] = True
                break
            try:
                diagnosis, suggestion = writer.draft(imp.kind, imp.title, imp.evidence,
                                                     KIND_FILES[imp.kind])
            except JobCancelled:
                raise
            except AnnotatorUnavailable as exc:
                exc.partial = out
                raise
            except Exception as exc:                              # noqa: BLE001
                log.warning("improvement %s: draft failed: %s", imp.id, exc)
                out["failed"] += 1
                self._count_failure(imp.id)
                streak += 1
                if streak >= _MAX_FAILURES_IN_A_ROW:
                    # Not quota: the rows, not the writer, are the likely
                    # cause. They sink in `undrafted`; the stage goes on.
                    log.warning("%d drafts in a row failed (last: improvement %s): "
                                "drafting ends for this cycle", streak, imp.id)
                    break
            else:
                streak = 0
                row = self.store.set_draft(imp.id, diagnosis, suggestion, writer.prompt_version,
                                           writer.provider, writer.model)
                if row is not None:
                    out["drafted"].append(row)
                    self._mirror(row)
            self.progress.advance()
        return out

    def decide(self, improvement_id: int, status: str | None,
               note: str | None) -> Improvement | None:
        """The stored row, or `None` for an unknown id; validation is the caller's."""
        row = self.store.decide(improvement_id, status, note)
        if row is not None:
            self._mirror(row)
        return row

    def _from_stuck_gaps(self) -> list[Improvement]:
        added: list[Improvement] = []
        try:
            stuck = sorted(self.gaps.measured(("stuck",)), key=lambda g: g.id)
            known = self.store.gap_ids()
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("stuck gaps not read, no proposal for them: %s", exc)
            return added
        for gap in stuck:
            if gap.id in known:
                continue
            try:
                detail = self.gaps.get(gap.id)
                if detail is None:
                    continue
                row = self.store.add(from_stuck_gap(detail))
            except JobCancelled:
                raise
            except Exception as exc:                              # noqa: BLE001
                log.warning("gap %s: proposal not written: %s", gap.id, exc)
                continue
            known.add(gap.id)
            if row is not None:
                added.append(row)
        return added

    def _from_coverage_refusals(self) -> list[Improvement]:
        added: list[Improvement] = []
        try:
            refusals = sorted(self.books.coverage_refusals(), key=lambda a: a.id or 0)
            known = self.store.book_kinds()
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("coverage refusals not read, no proposal for them: %s", exc)
            return added
        for attempt in refusals:
            try:
                imp = from_coverage_refusal(attempt)
                if imp is None or (imp.book_id, imp.kind) in known:
                    continue
                row = self.store.add(imp)
            except JobCancelled:
                raise
            except Exception as exc:                              # noqa: BLE001
                log.warning("attempt %s: proposal not written: %s", attempt.id, exc)
                continue
            known.add((imp.book_id, imp.kind))
            if row is not None:
                added.append(row)
        return added

    def _count_failure(self, improvement_id: int) -> None:
        try:
            self.store.add_draft_failure(improvement_id)
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("improvement %s: draft failure not counted: %s", improvement_id, exc)

    def _mirror(self, imp: Improvement) -> None:
        try:
            self.mirror.write(imp)
        except Exception as exc:                                  # noqa: BLE001
            log.warning("improvement %s: mirror not written: %s", imp.id, exc)
