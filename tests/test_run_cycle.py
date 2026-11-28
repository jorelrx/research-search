"""`RunGrowthCycle`: three stages in order, the judge capped by the LLM budget."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pytest

from application.growth.run_cycle import STAGES, RunGrowthCycle
from domain.growth.settings import GrowthSettings
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable

NOW = datetime(2026, 11, 28, 3, 0)


class RecordingProgress(NullProgress):
    def __init__(self):
        self.calls: list[tuple] = []

    def plan(self, labels):
        self.calls.append(("plan", tuple(labels)))

    def begin_stage(self, label, total=None):
        self.calls.append(("begin_stage", label))

    def end_stage(self, summary=""):
        self.calls.append(("end_stage",))


# `dataclasses.replace` copies `calls` by reference, so the clone the cycle
# runs appends to the list the test holds.
@dataclass
class FakeImport:
    calls: list = field(default_factory=list)
    progress: object = None

    def __call__(self, unanswered_lines, bad_answer_lines):
        self.calls.append((unanswered_lines, bad_answer_lines, self.progress))
        return {"imported": 1, "skipped": 0}


@dataclass
class FakeJudgeSample:
    calls: list = field(default_factory=list)
    progress: object = None
    error: Exception | None = None

    def __call__(self, judge, limit, since):
        self.calls.append((judge, limit, since, self.progress))
        if self.error:
            raise self.error
        return {"judged": limit}


@dataclass
class FakeGroup:
    calls: list = field(default_factory=list)
    progress: object = None

    def __call__(self, min_score):
        self.calls.append((min_score, self.progress))
        return {"assigned": 0, "created": 1}


class FakeStore:
    def __init__(self, gs: GrowthSettings):
        self.gs = gs
        self.reads = 0

    def get(self):
        self.reads += 1
        return self.gs


def _cycle(gs=None, progress=None, judge_error=None):
    built = []
    cycle = RunGrowthCycle(
        import_backlog=FakeImport(), judge_sample=FakeJudgeSample(error=judge_error),
        group_gaps=FakeGroup(), settings=FakeStore(gs or GrowthSettings()),
        judge_factory=lambda s: built.append(s) or "judge",
        read_backlog=lambda: (["u"], ["b"]), now=lambda: NOW,
        progress=progress or NullProgress())
    return cycle, built


def test_the_cycle_runs_three_stages_in_order():
    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress)
    result = cycle()
    assert progress.calls == [
        ("plan", STAGES),
        ("begin_stage", "1/3 import backlog"), ("end_stage",),
        ("begin_stage", "2/3 judge sample"), ("end_stage",),
        ("begin_stage", "3/3 group gaps"), ("end_stage",),
    ]
    assert result == {"backlog": {"imported": 1, "skipped": 0},
                      "judge": {"judged": 20}, "gaps": {"assigned": 0, "created": 1}}
    assert cycle.settings.reads == 1


def test_the_use_cases_inside_report_to_the_cycles_reporter():
    progress = RecordingProgress()
    cycle, _ = _cycle(GrowthSettings(gap_merge_score=0.7), progress=progress)
    cycle()
    assert cycle.import_backlog.calls == [(["u"], ["b"], progress)]
    assert cycle.judge_sample.calls[0][3] is progress
    assert cycle.group_gaps.calls == [(0.7, progress)]
    # The container's instances keep their own reporter.
    assert cycle.import_backlog.progress is None


def test_the_judge_limit_is_capped_by_the_llm_budget():
    cycle, _ = _cycle(GrowthSettings(judge_sample=20, max_llm_calls=5))
    cycle()
    (judge, limit, since, _progress), = cycle.judge_sample.calls
    assert (judge, limit) == ("judge", 5)
    assert since == NOW - timedelta(hours=24)


def test_the_judge_is_built_from_the_current_settings():
    gs = GrowthSettings(judge_provider="lm-studio", judge_model="m")
    cycle, built = _cycle(gs)
    cycle()
    assert built == [gs]


def test_a_judge_out_of_quota_stops_the_cycle_and_closes_its_stage():
    progress = RecordingProgress()
    cycle, _ = _cycle(progress=progress, judge_error=AnnotatorUnavailable("quota"))
    with pytest.raises(AnnotatorUnavailable):
        cycle()
    assert progress.calls[-2:] == [("begin_stage", "2/3 judge sample"), ("end_stage",)]
    assert cycle.group_gaps.calls == []


def test_the_growth_cycle_handler_runs_the_cycle_with_the_jobs_reporter():
    from types import SimpleNamespace

    from domain.jobs.job import Job, JobKind
    from presentation.api.handlers import build_handlers

    progress = RecordingProgress()
    cycle, _ = _cycle()
    handler = build_handlers(SimpleNamespace(run_growth_cycle=cycle))[JobKind.GROWTH_CYCLE]
    result = handler(Job(id="j", kind=JobKind.GROWTH_CYCLE, state="running"), progress)
    assert result["gaps"] == {"assigned": 0, "created": 1}
    assert progress.calls[0] == ("plan", STAGES)
    assert cycle.progress is not progress          # the container's instance is untouched
