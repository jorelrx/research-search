"""Stage `6/6 tune`: tune the search for the gaps books could not close.

Runs only when there is a tune target (`GapStore.tune_targets`: open or
diagnosed, misranked, or missing with at least one book attempt). Then:

1. **The tune** (`TuneSearch`): the grid's best candidate, judged, accepted
   beyond noise. It counts a tune attempt for the targets it covered.
2. **The concept route** (`ConceptRoute`) over the same targets: a misranked
   gap the concept route already reaches queues one `resolve_concepts`.
3. **The settle** (E-i), only when the tune measured (Q5): the targets are
   read again (their `tune_attempts` just changed), and each one that
   `stuck_after_tune` (books spent and a tune run, or a misranked gap tuned
   `MAX_TUNE_ATTEMPTS` times) is decided. With the candidate accepted, the
   gap is checked again under the new configuration (no book attempt is
   recorded): `closed` closes it, `open` makes it `stuck`, `deferred` leaves
   it for the next tune. Not accepted: `stuck`. Accepted but out of budget:
   nothing, the recheck waits for the next cycle.

A tune that failed in any other way than quota or cancellation (a failed
capture returns `measured: False`; an unexpected error is caught here) never
fails the stage and changes no gap. `AnnotatorUnavailable` and `JobCancelled`
rise. Running out of budget, in the tune or in a recheck, ends the stage
with `budget_exhausted`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.concept_route import ConceptRoute
from application.growth.tune_search import TuneSearch
from domain.growth.budget import BudgetExhausted
from domain.growth.gaps import stuck_after_tune
from domain.growth.ports import GapStore, RelevanceJudge
from domain.growth.settings import GrowthSettings
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)


@dataclass
class TuneGaps:
    """Never opens a stage: the cycle that calls it owns the numbering."""

    gaps: GapStore
    tune: TuneSearch
    concept_route: ConceptRoute
    check_gap: CheckGap
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, gs: GrowthSettings, judge: RelevanceJudge, budget: LlmBudget,
                 run_id: str) -> dict:
        targets = self.gaps.tune_targets()
        if not targets:
            return {"ran": False, "reason": "no gap to tune"}
        out: dict = {"ran": True, "closed": [], "stuck": []}
        out["tune"] = self._tune(gs, judge, budget, run_id)
        out["concepts"] = replace(self.concept_route, progress=self.progress)(
            targets, gs.diagnose_questions)
        exhausted = bool(out["tune"].get("budget_exhausted"))
        if out["tune"].get("measured"):
            exhausted = self._settle(gs, judge, budget, out) or exhausted
        if exhausted:
            out["budget_exhausted"] = True
        return out

    def _tune(self, gs: GrowthSettings, judge: RelevanceJudge, budget: LlmBudget,
              run_id: str) -> dict:
        try:
            return replace(self.tune, progress=self.progress)(
                judge, budget, gs.tune_min_net_wins, gs.tune_judge_calls, run_id=run_id)
        except (AnnotatorUnavailable, JobCancelled):
            raise
        except BudgetExhausted:
            return {"ran": True, "measured": False, "accepted": False,
                    "budget_exhausted": True}
        except Exception as exc:                                  # noqa: BLE001
            log.warning("tuning the search failed: %s", exc)
            return {"ran": True, "measured": False, "accepted": False,
                    "error": str(exc) or type(exc).__name__}

    def _settle(self, gs: GrowthSettings, judge: RelevanceJudge, budget: LlmBudget,
                out: dict) -> bool:
        """Settles the targets the tune has had its turn on; True when a
        recheck ran out of budget."""
        accepted = bool(out["tune"].get("accepted"))
        if accepted and out["tune"].get("budget_exhausted"):
            # The new configuration is active; its recheck waits for the next cycle.
            return False
        for g in self.gaps.tune_targets():
            if not stuck_after_tune(g, gs.max_book_attempts):
                continue
            if not accepted:
                self.gaps.set_state(g.id, "stuck")
                out["stuck"].append(g.id)
                continue
            self.progress.detail(f"checking gap {g.id} under the new search")
            check = self.check_gap(g.id, judge, budget, None)
            if check.get("budget_exhausted"):
                return True
            if check["outcome"] == "closed":
                out["closed"].append(g.id)
            elif check["outcome"] == "open":
                self.gaps.set_state(g.id, "stuck")
                out["stuck"].append(g.id)
        return False
