"""The daily growth cycle of Fase 1: import the backlog, judge a sample, group gaps.

Owns the three stage labels; the use cases inside only count within them.
The settings are read once, at the start: a change during the run applies to
the next cycle.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from application.growth.group_gaps import GroupGaps
from application.growth.import_backlog import ImportBacklog
from application.growth.judge_sample import JudgeSample
from domain.growth.ports import GrowthSettingsStore, RelevanceJudge
from domain.growth.settings import GrowthSettings
from shared.contracts.progress import NullProgress, ProgressReporter

STAGES = ("1/3 import backlog", "2/3 judge sample", "3/3 group gaps")

_JUDGE_WINDOW = timedelta(hours=24)


@dataclass
class RunGrowthCycle:
    import_backlog: ImportBacklog
    judge_sample: JudgeSample
    group_gaps: GroupGaps
    settings: GrowthSettingsStore
    judge_factory: Callable[[GrowthSettings], RelevanceJudge]
    read_backlog: Callable[[], tuple[list[str], list[str]]]
    now: Callable[[], datetime]
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self) -> dict:
        gs = self.settings.get()
        import_backlog = replace(self.import_backlog, progress=self.progress)
        judge_sample = replace(self.judge_sample, progress=self.progress)
        group_gaps = replace(self.group_gaps, progress=self.progress)

        self.progress.plan(list(STAGES))
        result: dict = {}
        with self._stage(STAGES[0]):
            if import_backlog.already_imported():
                # One-time (spec 6.3): the files are never read again; later
                # lines in them are left to the clients' feedback.
                result["backlog"] = {"imported": 0, "skipped": 0, "already_imported": True}
            else:
                unanswered, bad_answers = self.read_backlog()
                result["backlog"] = import_backlog(unanswered, bad_answers)
        with self._stage(STAGES[1]):
            # Each search judged is at most one call: the budget caps the sample.
            limit = min(gs.judge_sample, gs.max_llm_calls)
            result["judge"] = judge_sample(
                self.judge_factory(gs), limit, self.now() - _JUDGE_WINDOW)
        with self._stage(STAGES[2]):
            result["gaps"] = group_gaps(gs.gap_merge_score)
        return result

    @contextmanager
    def _stage(self, label: str) -> Iterator[None]:
        self.progress.begin_stage(label)
        try:
            yield
        finally:
            self.progress.end_stage()
