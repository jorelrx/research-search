"""The daily growth cycle: measure (stages 1-3), diagnose the gaps, grow books,
tune the search, then close what the tune fixed and propose what nothing did.

Owns the seven stage labels; the use cases inside only count within them.
The settings are read once, at the start: a change during the run applies to
the next cycle. One LLM budget serves the whole cycle, keyed by the cycle's
job id, and so do the judge (built once) and the followups the cycle queues.
Each stage that returns writes its diary under that id right away; the diary
never fails the cycle.

An exhausted budget is not a failure (D-b): the stage that hit it returns
`budget_exhausted`, the cycle notes it and skips every later stage but the
last two. The tune still runs with judging disabled (`tune_judge_calls = 0`
for that run): it measures, accepts or rejects on what is already judged, and
settles the gaps it can without a call. The seventh stage, close and propose,
**always runs** (P-b): its proposal rows cost no LLM, and it skips by itself
what the budget no longer covers. The diagnosis leaves the last
`GROW_RESERVE` calls to the grow stage and reports `reserved` when it stops
there: not exhaustion, so the grow stage runs.

The last act queues a `growth_mind` job, so it runs after the day's ingests
and followups; an exception (quota, cancellation) fails the job before that,
after writing the diary of what the stopped stage did (`exc.partial`, which
the stage use cases set). The one exception to that rule: quota in stage 7
(a rerun or a draft) ends that stage with `unavailable`; the cycle writes the
stage's diary and the budget and queues the mind, then fails the job with
`AnnotatorUnavailable`.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from application.growth.budget import LlmBudget
from application.growth.close_and_propose import CloseAndPropose
from application.growth.diagnose_gaps import DiagnoseGaps
from application.growth.diary import GrowthDiary
from application.growth.grow_books import GrowBooks
from application.growth.group_gaps import GroupGaps
from application.growth.import_backlog import ImportBacklog
from application.growth.judge_sample import JudgeSample
from application.growth.tune_gaps import TuneGaps
from domain.growth.diary import stage_events
from domain.growth.ports import (GrowthLedger, GrowthSettingsStore, ImprovementWriter,
                                 Librarian, QuestionInventor, RelevanceJudge)
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind, JobState
from domain.jobs.ports import JobStore
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled, QuotaExhausted

log = logging.getLogger(__name__)

STAGES = ("1/7 import backlog", "2/7 judge sample", "3/7 group gaps", "4/7 diagnose",
          "5/7 grow", "6/7 tune", "7/7 close and propose")

_JUDGE_WINDOW = timedelta(hours=24)

BUDGET_EXHAUSTED = "budget exhausted"


@dataclass
class RunGrowthCycle:
    import_backlog: ImportBacklog
    judge_sample: JudgeSample
    group_gaps: GroupGaps
    settings: GrowthSettingsStore
    judge_factory: Callable[[GrowthSettings], RelevanceJudge]
    read_backlog: Callable[[], tuple[list[str], list[str]]]
    now: Callable[[], datetime]
    diagnose_gaps: DiagnoseGaps
    grow_books: GrowBooks
    ledger: GrowthLedger
    librarian_factory: Callable[[GrowthSettings], Librarian]
    inventor_factory: Callable[[GrowthSettings], QuestionInventor]
    jobs: JobStore
    tune_gaps: TuneGaps
    close_and_propose: CloseAndPropose
    writer_factory: Callable[[GrowthSettings], ImprovementWriter]
    diary: GrowthDiary
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, cycle_id: str = "") -> dict:
        gs = self.settings.get()
        # A resumed job (same id) keeps the number its first run got.
        number = (self.ledger.cycle_number(cycle_id) if cycle_id
                  else self.ledger.next_cycle())
        budget = LlmBudget(self.ledger, cycle_id or f"cycle-{number}", gs.max_llm_calls)
        judge = self.judge_factory(gs)
        import_backlog = replace(self.import_backlog, progress=self.progress)
        judge_sample = replace(self.judge_sample, progress=self.progress)
        group_gaps = replace(self.group_gaps, progress=self.progress)
        diagnose_gaps = replace(self.diagnose_gaps, progress=self.progress)
        grow_books = replace(self.grow_books, progress=self.progress)
        tune_gaps = replace(self.tune_gaps, progress=self.progress)

        def backlog() -> dict:
            if import_backlog.already_imported():
                # One-time (spec 6.3): the files are never read again; later
                # lines in them are left to the clients' feedback.
                return {"imported": 0, "skipped": 0, "already_imported": True}
            unanswered, bad_answers = self.read_backlog()
            return import_backlog(unanswered, bad_answers)

        def judge_stage() -> dict:
            # Each search judged is at most one call: the budget caps the sample.
            limit = min(gs.judge_sample, gs.max_llm_calls)
            return judge_sample(judge, limit, self.now() - _JUDGE_WINDOW, budget=budget)

        stages: list[tuple[str, str, Callable[[], dict]]] = [
            (STAGES[0], "backlog", backlog),
            (STAGES[1], "judge", judge_stage),
            (STAGES[2], "gaps", lambda: group_gaps(gs.gap_merge_score)),
            (STAGES[3], "diagnose",
             lambda: diagnose_gaps(judge, budget, gs.diagnose_questions)),
            (STAGES[4], "grow",
             lambda: grow_books(gs, self.librarian_factory(gs), self.inventor_factory(gs),
                                judge, budget, number)),
        ]

        def tune_stage() -> dict:
            # With the budget spent by an earlier stage the tune still
            # measures and decides on what is already judged: no judge call.
            tune_gs = replace(gs, tune_judge_calls=0) if "note" in result else gs
            return tune_gaps(tune_gs, judge, budget, budget.cycle_id)

        def close_stage() -> dict:
            close = replace(self.close_and_propose, progress=self.progress)
            return close(judge, self.writer_factory(gs), budget,
                         (result.get("tune") or {}).get("tune"))

        def run_stage(label: str, key: str, run: Callable[[], dict]) -> None:
            try:
                with self._stage(label):
                    result[key] = run()
            except (AnnotatorUnavailable, JobCancelled) as exc:
                # What the stage wrote before it stopped goes in the diary.
                if exc.partial is not None:
                    self.diary.write(budget.cycle_id, stage_events, key, exc.partial)
                    result[key] = exc.partial
                result["budget"] = {"limit": budget.limit, "used": _used(budget)}
                if isinstance(exc, QuotaExhausted):
                    # A quota stop is waiting, not a failure: the day's
                    # analysis and mind still queue (they stop at once too if
                    # the quota is still out, at no cost) and the job's
                    # result is the cycle so far.
                    result["note"] = "quota exhausted"
                    try:
                        queue_followers()
                    except Exception:                              # noqa: BLE001
                        # An enqueue error must not mask the quota stop.
                        log.warning("queueing the followers after a quota stop failed",
                                    exc_info=True)
                exc.partial = result
                raise
            self.diary.write(budget.cycle_id, stage_events, key, result[key])

        def queue_followers() -> None:
            """The day's analysis, then the mind: FIFO runs the bounded
            analysis first. Neither is queued twice."""
            for kind, key in ((JobKind.GAP_ANALYSIS, "analysis_job_id"),
                              (JobKind.GROWTH_MIND, "mind_job_id")):
                if not self.jobs.list_jobs(1, state=JobState.QUEUED, kind=kind):
                    result[key] = self.jobs.enqueue(kind, None, {"cycle_id": budget.cycle_id})

        def note_exhaustion(key: str) -> None:
            if result[key].get("budget_exhausted") and "note" not in result:
                self.progress.note(BUDGET_EXHAUSTED)
                result["note"] = BUDGET_EXHAUSTED

        self.progress.plan(list(STAGES))
        result: dict = {"cycle": number}
        for label, key, run in stages:
            run_stage(label, key, run)
            if result[key].get("budget_exhausted"):
                note_exhaustion(key)
                break
        run_stage(STAGES[5], "tune", tune_stage)
        note_exhaustion("tune")
        run_stage(STAGES[6], "close", close_stage)
        note_exhaustion("close")
        result["budget"] = {"limit": budget.limit, "used": _used(budget)}
        queue_followers()
        if "unavailable" in result["close"]:
            # Quota in a rerun or while drafting (V4): the stage's diary, the
            # budget, the analysis and the mind are already in; the job stops
            # now, with what was done kept (and carried as `partial`).
            if result["close"].get("quota"):
                result["note"] = "quota exhausted"
                raise QuotaExhausted(result["close"]["unavailable"], partial=result,
                                     resets_at=result["close"].get("quota_resets_at", ""))
            raise AnnotatorUnavailable(result["close"]["unavailable"], partial=result)
        return result

    @contextmanager
    def _stage(self, label: str) -> Iterator[None]:
        self.progress.begin_stage(label)
        try:
            yield
        finally:
            self.progress.end_stage()


def _used(budget: LlmBudget) -> int:
    """The calls spent, for the result: a read that fails (the database a
    stop came from, say) must not replace the stage's own exception, nor the
    stage-7 quota stop raised after it. 0 when it could not be read, as in
    `AnalyseGaps._used`."""
    try:
        return budget.used()
    except Exception as exc:                                      # noqa: BLE001
        log.warning("growth cycle: budget not read: %s", exc)
        return 0
