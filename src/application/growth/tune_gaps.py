"""Stage `6/7 tune`: tune the search for the gaps books could not close.

Runs only when there is a tune target (`GapStore.tune_targets`: open or
diagnosed, misranked, or missing with at least one book attempt). Then:

1. **The tune** (`TuneSearch`): the grid's best candidate, judged, accepted
   beyond noise. It counts a tune attempt for the targets it covered.
2. **The concept route** (`ConceptRoute`) over the same targets: a misranked
   gap the concept route already reaches queues one `resolve_concepts`.
3. **The settle** (E-i), only when the tune measured (Q5): the targets are
   read again (their tune marks just changed), and each one that
   `stuck_after_tune` (a missing gap with its books spent and a tune that
   ran after its last book attempt — never one from before it — or a
   misranked gap tuned `MAX_TUNE_ATTEMPTS` times; the store counts at most
   one tune attempt per version and day) is decided under the **active** search
   configuration, whether this run's candidate was accepted or not. A gap
   is made `stuck` only after a recheck that decided under the active
   version (`rechecked_config`): one not rechecked under it yet is rechecked
   first (`CheckGap` without an attempt, from the cycle's budget) and the
   version is recorded when the check decides. `closed` closes it; `open`
   makes it `stuck`; `deferred`, a failing check or no budget left leaves it
   `open` for the next cycle, so an accepted configuration whose recheck had
   to wait is still rechecked before a later rejected tune can decide.

A tune that failed in any other way than quota or cancellation (a failed
capture returns `measured: False`; an unexpected error is caught here) never
fails the stage and changes no gap. A recheck that fails the same way is
counted in `failed` and the next gap is settled. `AnnotatorUnavailable` and
`JobCancelled` rise, with `partial` set to the stage's result so far (the
tune, and the gaps already closed or made stuck), for the cycle's diary. Running out of budget, before the stage, in the tune or
in a recheck, ends the stage with `budget_exhausted`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.concept_route import ConceptRoute
from application.growth.partial import keeps_partial
from application.growth.tune_search import TuneSearch
from application.retrieval.active_config import ActiveSearchConfig
from domain.growth.budget import BudgetExhausted
from domain.growth.gaps import GapSummary, stuck_after_tune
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
    active: ActiveSearchConfig
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, gs: GrowthSettings, judge: RelevanceJudge, budget: LlmBudget,
                 run_id: str) -> dict:
        targets = self.gaps.tune_targets()
        if not targets:
            return {"ran": False, "reason": "no gap to tune"}
        out: dict = {"ran": True, "closed": [], "stuck": [], "failed": 0}
        # Quota or a cancellation carries what was settled so far.
        with keeps_partial(out):
            out["tune"] = self._tune(gs, judge, budget, run_id)
            out["concepts"] = replace(self.concept_route, progress=self.progress)(
                targets, gs.diagnose_questions)
            # A budget already spent (the cycle runs this stage with judging
            # off after an earlier stage exhausted it) starts no recheck either.
            exhausted = bool(out["tune"].get("budget_exhausted")) or budget.remaining() == 0
            if out["tune"].get("measured"):
                exhausted = self._settle(gs, judge, budget, exhausted, out) or exhausted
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
            log.warning("tuning the search failed: %s", exc, exc_info=True)
            return {"ran": True, "measured": False, "accepted": False,
                    "error": str(exc) or type(exc).__name__}

    def _settle(self, gs: GrowthSettings, judge: RelevanceJudge, budget: LlmBudget,
                exhausted: bool, out: dict) -> bool:
        """Settles the targets the tune has had its turn on; True when a
        recheck ran out of budget. With the budget already spent, only the
        gaps decided under the active version are settled."""
        _params, version = self.active.current()
        if version is None:
            return False
        for g in self.gaps.tune_targets():
            if not stuck_after_tune(g, gs.max_book_attempts):
                continue
            if g.rechecked_config != version:
                if exhausted:
                    continue                    # its recheck waits for the next cycle
                outcome = self._recheck(g, judge, budget, version, out)
                if outcome == "budget_exhausted":
                    exhausted = True
                    continue
                if outcome == "closed":
                    out["closed"].append(g.id)
                if outcome != "open":
                    continue
            self.gaps.set_state(g.id, "stuck")
            out["stuck"].append(g.id)
        return exhausted

    def _recheck(self, g: GapSummary, judge: RelevanceJudge, budget: LlmBudget,
                 version: int, out: dict) -> str:
        """`closed`/`open` (recorded under `version`), `deferred`,
        `budget_exhausted` or `failed`."""
        self.progress.detail(f"checking gap {g.id} under search config {version}")
        try:
            check = self.check_gap(g.id, judge, budget, None)
        except (AnnotatorUnavailable, JobCancelled):
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("rechecking gap %s failed: %s", g.id, exc, exc_info=True)
            out["failed"] += 1
            return "failed"
        if check.get("budget_exhausted"):
            return "budget_exhausted"
        if check["outcome"] in ("closed", "open"):
            self.gaps.set_rechecked(g.id, version)
        return check["outcome"]
