"""Tune the search: the grid's best candidate, judged, accepted beyond noise, recorded.

One run measures the active configuration and every configuration of
`grid(active)` over a single capture (`TuneMeasure`). Each candidate is scored
by its net wins against the active one, question by question; the best
(`rank_scored`, E-g) is the only one whose unjudged top-8 passages are judged,
and only while the judge could still change the verdict: with `net +
potential < min_net_wins` no call is made (E-e, E-f). The verdicts are stored
as searches of origin `tune`, so they count for the question again on the
next run.

The best is accepted when its net wins reach the minimum, its family's gold
degradation table is no worse than the active's, and it loses no question of
a closed gap. Accepted or not, it is recorded in `search_config` with its
measures; accepted, it becomes the active one.

Only a run that measured counts a tune attempt, and only for the covered gaps
that are tune targets at the time of the run (misranked, or missing with a
book attempt): a gap merely covered by the measurement set is not waiting for
a tune. A capture or replay that fails (`CaptureFailed`) records no
configuration and counts no attempt (T7), even after judge calls — the
verdicts already stored stay. A run with nothing to measure (no question, no
candidate) changes nothing either.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import ClassVar

from application.evaluation.metrics import degradation, metrics
from application.growth.budget import LlmBudget
from application.growth.search_and_judge import SearchAndJudge
from application.growth.tune_measure import CaptureFailed, Replayed, TuneMeasure, Verdicts
from application.retrieval.active_config import ActiveSearchConfig
from domain.evaluation.tuning import (
    MeasureQuestion, Scored, acceptance, compare, family, grid, is_hit, rank_scored,
)
from domain.growth.budget import BudgetExhausted
from domain.growth.ports import GapStore, GrowthLedger, GrowthSettingsStore, RelevanceJudge
from domain.growth.records import split_passage_key
from domain.growth.settings import GrowthSettings
from domain.retrieval.passage import Passage
from domain.retrieval.ports import SearchConfigStore
from domain.retrieval.search_config import SearchParams
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

_MAX_FAILURES_IN_A_ROW = 3
# Marks a judge verdict never overwrites.
_KEPT_MARKS = ("client", "relevant")
_NOT_MEASURED = {"accepted": False, "measured": False}


def _keys(passages: list[Passage]) -> list[tuple[int, str]]:
    return [(p.fragment.book_id, p.fragment.path) for p in passages]


def _judge_order(q: MeasureQuestion) -> int:
    """E-f: an open (or diagnosed) gap's question first, then a closed gap's,
    then a served one; `sorted` keeps the set's order within each."""
    if q.kind == "gap":
        return 1 if q.gap_state == "closed" else 0
    return 2


def _failed(exc: CaptureFailed) -> dict:
    return {"ran": True, "captured": False, "error": str(exc) or type(exc).__name__,
            **_NOT_MEASURED}


class _Replays:
    """Every configuration replayed at most once per run, memoised by `key()`."""

    def __init__(self, measure: TuneMeasure, questions: list[MeasureQuestion],
                 captured: dict):
        self._measure = measure
        self._questions = questions
        self._captured = captured
        self._done: dict[tuple, Replayed] = {}

    def __call__(self, params: SearchParams) -> Replayed:
        key = params.key()
        if key not in self._done:
            self._done[key] = self._measure.replay(params, self._questions, self._captured)
        return self._done[key]


@dataclass
class TuneSearch:
    measure: TuneMeasure
    configs: SearchConfigStore
    active: ActiveSearchConfig
    judge_search: SearchAndJudge
    gaps: GapStore
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, judge: RelevanceJudge, budget: LlmBudget, min_net_wins: int,
                 judge_calls: int, run_id: str = "", origin: str = "growth") -> dict:
        """`ran`/`captured`/`measured`/`accepted` say how far the run went.

        `AnnotatorUnavailable` and `JobCancelled` rise with nothing recorded in
        `search_config` and no tune attempt counted; `BudgetExhausted` only
        stops the judging (`budget_exhausted` in the result).
        """
        params, version = self.active.current()
        if version is None:
            return {"ran": False, "reason": "no search config"}
        # Bound to this run's progress, and with a replay cache of its own:
        # a passage's text is read once per run, never kept across runs.
        measure = replace(self.measure, progress=self.progress)
        questions, verdicts, covered = measure.questions()
        if not questions:
            return {"ran": True, "captured": True, "questions": 0, **_NOT_MEASURED}

        candidates = grid(params)
        try:
            replays = self._replay_all(measure, questions, params, candidates)
        except CaptureFailed as exc:
            return _failed(exc)
        if not candidates:
            return {"ran": True, "captured": True, "candidates": 0, "covered_gaps": covered,
                    **_NOT_MEASURED}

        gold = [q for q in questions if q.kind == "gold"]

        def hits(rep: Replayed) -> dict[str, bool]:
            return {q.id: is_hit(q, rep.ranks.get(q.id), _keys(rep.top.get(q.id, [])),
                                 verdicts.get(q.norm, {}))
                    for q in questions}

        def gold_metrics(rep: Replayed) -> dict | None:
            return metrics({q.id: rep.ranks.get(q.id) for q in gold}) if gold else None

        active_rep = replays(params)
        active_hits = hits(active_rep)
        scored = [Scored(c, compare(active_hits, hits(replays(c)))[0],
                         (gold_metrics(replays(c)) or {}).get("mrr", 0.0))
                  for c in candidates]
        best = rank_scored(scored, params)[0].params
        best_rep = replays(best)

        judging = self._judge(questions, verdicts, active_rep, best_rep, best, hits, judge,
                              budget, min_net_wins, judge_calls, run_id)

        try:
            degraded = {"active": self._degradation(gold, replays, params),
                        "candidate": self._degradation(gold, replays, best)}
        except CaptureFailed as exc:
            return {**_failed(exc), "judged": judging["judged"]}

        active_hits, best_hits = hits(active_rep), hits(best_rep)
        net, candidate_only, active_only = compare(active_hits, best_hits)
        closed_lost = [q.id for q in questions
                       if q.kind == "gap" and q.gap_state == "closed"
                       and active_hits[q.id] and not best_hits[q.id]]
        accepted, reasons = acceptance(net, min_net_wins, degraded["active"],
                                       degraded["candidate"], closed_lost)
        measures = {
            "run": run_id, "compared_to": version,
            "questions": {kind: sum(1 for q in questions if q.kind == kind)
                          for kind in ("gold", "gap", "served")},
            "candidates": len(candidates), "net_wins": net,
            "candidate_only": candidate_only, "active_only": active_only,
            "gold": {"active": gold_metrics(active_rep), "candidate": gold_metrics(best_rep)},
            "degradation": degraded, "closed_lost": closed_lost,
            "judged": judging["judged"], "judge_failed": judging["judge_failed"],
            "budget_exhausted": judging["budget_exhausted"],
            "accepted": accepted, "reasons": reasons,
        }
        row = self.configs.add(best, origin, accepted, measures)
        if accepted:
            self.active.invalidate()

        targets = {g.id for g in self.gaps.tune_targets()}
        tuned = [gap_id for gap_id in covered if gap_id in targets]
        if tuned:
            self.gaps.add_tune_attempt(tuned)

        out = {"ran": True, "captured": True, "measured": True,
               "candidates": len(candidates), "accepted": accepted,
               "version": row.version, "net_wins": net, "judged": judging["judged"],
               "covered_gaps": covered, "tuned_gaps": tuned}
        if judging["budget_exhausted"]:
            out["budget_exhausted"] = True
        return out

    def _replay_all(self, measure: TuneMeasure, questions: list[MeasureQuestion],
                    params: SearchParams, candidates: list[SearchParams]) -> _Replays:
        """Capture every strategy any configuration uses, once; replay the
        active one and every candidate."""
        configurations = [params, *candidates]
        names = tuple(dict.fromkeys(n for p in configurations for n in p.strategies))
        captured = measure.capture(questions, names)
        replays = _Replays(measure, questions, captured)
        self.progress.set_total(len(configurations))
        for p in configurations:
            replays(p)
            self.progress.advance()
        return replays

    def _judge(self, questions: list[MeasureQuestion], verdicts: Verdicts,
               active_rep: Replayed, best_rep: Replayed, best: SearchParams,
               hits: Callable[[Replayed], dict[str, bool]], judge: RelevanceJudge,
               budget: LlmBudget, min_net_wins: int, judge_calls: int,
               run_id: str) -> dict:
        """Judge the best's unjudged passages, while that can change the verdict."""
        def unjudged(q: MeasureQuestion) -> list[Passage]:
            marks = verdicts.get(q.norm, {})
            return [p for p in best_rep.top.get(q.id, [])
                    if (p.fragment.book_id, p.fragment.path) not in marks]

        best_hits = hits(best_rep)
        queue = sorted((q for q in questions
                        if q.kind != "gold" and not best_hits[q.id] and unjudged(q)),
                       key=_judge_order)
        out = {"judged": 0, "judge_failed": 0, "budget_exhausted": False}
        calls = streak = 0
        params = {"tune": run_id, "config": best.to_dict(), "unjudged_only": True}
        while queue and calls < judge_calls:
            net, _, _ = compare(hits(active_rep), hits(best_rep))
            if net + len(queue) < min_net_wins:
                break
            q = queue.pop(0)
            calls += 1
            self.progress.detail(f"judging {q.question[:60]}")
            try:
                result = self.judge_search.judge_passages(q.question, params, "tune",
                                                          unjudged(q), judge, budget)
            except BudgetExhausted:
                out["budget_exhausted"] = True
                break
            except (AnnotatorUnavailable, JobCancelled):
                raise
            except Exception as exc:                                  # noqa: BLE001
                log.warning("judging tune question %r failed: %s", q.question[:60], exc)
                out["judge_failed"] += 1
                streak += 1
                if streak >= _MAX_FAILURES_IN_A_ROW:
                    raise AnnotatorUnavailable(
                        f"{_MAX_FAILURES_IN_A_ROW} tune questions in a row failed to judge "
                        f"(last: {q.question[:60]!r})") from exc
                continue
            streak = 0
            if result.judgement is None:
                continue
            out["judged"] += 1
            marks = verdicts.setdefault(q.norm, {})
            for key, verdict in result.judgement.passages.items():
                passage = split_passage_key(key)
                if marks.get(passage) not in _KEPT_MARKS:
                    marks[passage] = verdict
        return out

    @staticmethod
    def _degradation(gold: list[MeasureQuestion], replays: _Replays,
                     params: SearchParams) -> int | None:
        """The top-1 gold hits `params`' family loses going bigger (None: no gold)."""
        if not gold:
            return None
        members = family(params)
        results = {",".join(m.strategies): {q.id: replays(m).ranks.get(q.id) for q in gold}
                   for m in members}
        configs = [{"name": ",".join(m.strategies), "strategies": list(m.strategies)}
                   for m in members]
        return len(degradation(results, configs))


@dataclass
class TuneSearchJob:
    """The manual `tune_search` job: one stage, its own budget under the job id."""

    STAGES: ClassVar[tuple[str, ...]] = ("1/1 tune",)

    tune: TuneSearch
    settings: GrowthSettingsStore
    ledger: GrowthLedger
    judge_factory: Callable[[GrowthSettings], RelevanceJudge]
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, run_id: str) -> dict:
        self.progress.plan(list(self.STAGES))
        self.progress.begin_stage(self.STAGES[0])
        try:
            gs = self.settings.get()
            budget = LlmBudget(self.ledger, run_id, gs.max_llm_calls)
            return replace(self.tune, progress=self.progress)(
                self.judge_factory(gs), budget, gs.tune_min_net_wins, gs.tune_judge_calls,
                run_id=run_id)
        finally:
            self.progress.end_stage()
