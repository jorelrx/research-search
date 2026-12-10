"""Stage 7: close what the accepted search configuration fixed, then propose.

1. **The reruns**, only when the tune stage measured and its candidate was
   accepted: the open or diagnosed gaps the measurement covered
   (`covered_gaps`) are checked again (`CheckGap` without an attempt) under
   the new active configuration. A gap already rechecked under the active
   version (the tune stage's settle did it this cycle) is skipped. A check
   that decides (`closed`/`open`) records the version (`set_rechecked`);
   `closed` is reported in `closed`; `deferred` (a broken rerun, too few
   verdicts) leaves the gap untouched and is reported in `deferred`. Running
   out of budget stops the reruns (that gap is neither deferred nor counted);
   a budget already spent when the stage starts (or one that cannot be read)
   runs none of them, and no draft either.
2. **The rows** (`ProposeImprovements.collect`), always: they cost no LLM.
3. **The drafts** (`ProposeImprovements.draft`), only when the reruns left
   budget: the judge spends before the writer.

`rechecked` counts the checks that returned a result, the one that ran out of
budget excluded. `AnnotatorUnavailable` (quota) in a rerun stops the reruns
and, like quota in the drafts, ends the stage with `unavailable` (its
message): the rows are still written, no draft is attempted, and the cycle
reports the stage, then fails the job (V4). `JobCancelled` rises, with
`partial` set to what the stage did so far. Another failing rerun is counted
in `failed` and the next gap is checked. Nothing else fails the stage.
Never opens a stage: the cycle owns the numbering.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.partial import keeps_partial
from application.growth.propose import ProposeImprovements
from application.retrieval.active_config import ActiveSearchConfig
from domain.growth.improvements import Improvement
from domain.growth.ports import GapStore, ImprovementWriter, RelevanceJudge
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled, QuotaExhausted

log = logging.getLogger(__name__)

_RERUN_STATES = ("open", "diagnosed")


def _summary(i: Improvement) -> dict:
    return {"id": i.id, "gap_id": i.gap_id, "book_id": i.book_id, "kind": i.kind,
            "drafted": i.drafted}


@dataclass
class CloseAndPropose:
    gaps: GapStore
    check_gap: CheckGap
    propose: ProposeImprovements
    active: ActiveSearchConfig
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, judge: RelevanceJudge, writer: ImprovementWriter, budget: LlmBudget,
                 tune: dict | None) -> dict:
        """`{"rechecked", "closed", "deferred", "failed", "improvements":
        {"written", "drafted", "failed"}}`, plus `"budget_exhausted": True`
        and `"unavailable": "<message>"`."""
        out: dict = {"rechecked": 0, "closed": [], "deferred": [], "failed": 0}
        with keeps_partial(out):
            accepted = bool(tune and tune.get("measured") and tune.get("accepted"))
            # A spent budget runs no rerun: the check would record a rerun
            # search it could not judge.
            exhausted = accepted and (self._spent(budget) or self._rerun(
                set(tune.get("covered_gaps", [])), judge, budget, out))

            propose = replace(self.propose, progress=self.progress)
            written = self._collect(propose)
            out["improvements"] = {"written": [_summary(i) for i in written],
                                   "drafted": [], "failed": 0}
            if not exhausted and "unavailable" not in out:
                drafted = self._draft(propose, writer, budget, out)
                exhausted = bool(drafted.get("budget_exhausted"))
                out["improvements"]["drafted"] = [_summary(i)
                                                  for i in drafted.get("drafted", [])]
                out["improvements"]["failed"] = drafted.get("failed", 0)
            if exhausted:
                out["budget_exhausted"] = True
        return out

    @staticmethod
    def _spent(budget: LlmBudget) -> bool:
        """Whether no call is left; a budget that cannot be read counts as
        spent (no rerun, no draft), the rows are still written."""
        try:
            return budget.remaining() == 0
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("budget not read, no rerun: %s", exc, exc_info=True)
            return True

    def _rerun(self, covered: set[int], judge: RelevanceJudge, budget: LlmBudget,
               out: dict) -> bool:
        """Reruns the covered gaps; True when a check ran out of budget."""
        try:
            _params, version = self.active.current()
            targets = [g for g in self.gaps.measured(_RERUN_STATES)
                       if g.id in covered
                       and (version is None or g.rechecked_config != version)]
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("covered gaps not read, none rerun: %s", exc, exc_info=True)
            return False
        self.progress.set_total(len(targets))
        for g in targets:
            self.progress.detail(f"rechecking gap {g.id} under search config {version}")
            try:
                check = self.check_gap(g.id, judge, budget, None)
            except JobCancelled:
                raise
            except AnnotatorUnavailable as exc:
                # V4: the reruns stop; the rows are still written, no draft.
                out["unavailable"] = str(exc) or type(exc).__name__
                _quota(exc, out)
                return False
            except Exception as exc:                              # noqa: BLE001
                log.warning("rechecking gap %s failed: %s", g.id, exc, exc_info=True)
                out["failed"] += 1
                self.progress.advance()
                continue
            if check.get("budget_exhausted"):
                return True
            out["rechecked"] += 1
            outcome = check["outcome"]
            if outcome in ("closed", "open") and version is not None:
                self._record(g.id, version)
            if outcome == "closed":
                out["closed"].append(g.id)
            elif outcome == "deferred":
                out["deferred"].append(g.id)
            self.progress.advance()
        return False

    def _record(self, gap_id: int, version: int) -> None:
        try:
            self.gaps.set_rechecked(gap_id, version)
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("gap %s: recheck under version %s not recorded: %s",
                        gap_id, version, exc)

    @staticmethod
    def _collect(propose: ProposeImprovements) -> list[Improvement]:
        try:
            return propose.collect()
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("proposals not written: %s", exc, exc_info=True)
            return []

    @staticmethod
    def _draft(propose: ProposeImprovements, writer: ImprovementWriter, budget: LlmBudget,
               out: dict) -> dict:
        try:
            return propose.draft(writer, budget)
        except JobCancelled:
            raise
        except AnnotatorUnavailable as exc:
            out["unavailable"] = str(exc) or type(exc).__name__
            _quota(exc, out)
            return exc.partial or {"drafted": [], "failed": 0}
        except Exception as exc:                                  # noqa: BLE001
            log.warning("drafting the proposals failed: %s", exc, exc_info=True)
            return {"drafted": [], "failed": 0}


def _quota(exc: AnnotatorUnavailable, out: dict) -> None:
    """A quota stop is marked (`quota`), with the moment the provider said the
    quota comes back (`quota_resets_at`) when it said one: the cycle raises
    its own `QuotaExhausted` from these and the job keeps the time."""
    if isinstance(exc, QuotaExhausted):
        out["quota"] = True
        if exc.resets_at:
            out["quota_resets_at"] = exc.resets_at
