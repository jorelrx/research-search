"""The daily `gap_analysis` job (spec 6.4): which search paths serve each gap.

Three stages, owned here: `1/3 sync claim vectors` (the claim index the
`claim` path reads), `2/3 analyse gaps` and `3/3 summarise`.

Every gap outside `closed` has a mark (`fingerprint`): the active search
configuration, its first `max_questions` distinct questions and the books of
its completed attempts with their mind phase. A gap whose mark equals its last
analysis' and is younger than a week is skipped at no cost. The others, never
analysed first and then in the queue's priority, are analysed question by
question:

- each strategy (`dense`, `lexical`, `sparse`, `concept`, `claim`) is
  captured once, 150 deep, against one prepared query;
- the ten paths of `domain.growth.analysis.PATHS` are read off the capture —
  the five alone, and the active configuration replayed through the real
  `SearchAcervo` plain, with the cross-encoder over 12 and over 40 candidates,
  and with `concept` or `claim` added at weight 1.0;
- relevance is the tune's (E-d): a judge `relevant` on any search of the
  question, a client's passage, the diagnosis' evidence. The passages still
  unjudged in some path's top 8 go to the judge (24 per call, two calls per
  question), recorded as searches of origin `analysis`.

An analysis is saved whole or not at all: a budget that runs out stops the run
and the gap at hand keeps its old mark (it is analysed again next day). A
failing `concept`/`claim` capture (or a claim sync that failed in stage 1)
makes its path and the active one with it added *unavailable*: rank
`unknown`, never a judged miss, so no `nobody` or `mind_rescues` rests on it;
the analysis is saved under a mark that names those paths, which the next run
never computes, so the gap is analysed again the next day. A failing `dense`/`lexical`/`sparse` capture, a replay that raises or a
judgement that could not be recorded fails the gap, unsaved, and the run goes
on with the next (an outage never leaves a mark that would skip the gap for a
week). Three gaps in a row whose judge failed stop the run as
`AnnotatorUnavailable`; quota (`QuotaExhausted`) and cancellation rise with the
result so far as `partial`.
"""
from __future__ import annotations

import copy
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from application.evaluation.replay import (
    CAPTURE_LIMIT, CachingHydrator, ReplayDefaults, capture, replay_search,
)
from application.growth.budget import LlmBudget
from application.growth.diary import GrowthDiary
from application.growth.search_and_judge import SearchAndJudge
from application.growth.tune_measure import lend_evidence
from domain.growth.analysis import (
    PATHS, TOP, UNKNOWN, analysis_stage, causes, first_relevant, fingerprint, is_due,
    served_by, summarise, to_judge,
)
from domain.growth.budget import BudgetExhausted
from domain.growth.diary import analysis_events
from domain.growth.gaps import GapQuestion, GapSummary, normalise_question
from domain.growth.ports import GapAnalysisStore, GapStore, GrowthBooks, RelevanceJudge, SearchLog
from domain.growth.records import passage_key
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage
from domain.retrieval.ports import PassageHydrator, Reranker, SearchConfigSource
from domain.retrieval.query import Query
from domain.retrieval.search_config import SearchParams
from domain.retrieval.strategy import RetrievalStrategy
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

STAGES = ("1/3 sync claim vectors", "2/3 analyse gaps", "3/3 summarise")
ANALYSED_STATES = ("open", "diagnosed", "stuck")
ORIGIN = "analysis"
BASE_STRATEGIES = ("dense", "lexical", "sparse")
RERANK_PATHS = {"active+rerank12": 12, "active+rerank40": 40}
MIND_ADDED = {"active+concept": "concept", "active+claim": "claim"}
_MAX_JUDGE_FAILURES_IN_A_ROW = 3

Key = tuple[int, str]


class GapFailed(Exception):
    """The gap cannot be analysed now: nothing is saved for it."""


class _NoQuestions(Exception):
    """The gap has no question to analyse (counted apart, never `skipped`)."""


class _JudgeFailed(GapFailed):
    """The judge failed on one of the gap's questions (not quota, not budget)."""


def _message(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


@dataclass
class _Path:
    top: list[Key]
    empty: bool
    took_ms: int
    # The path could not be measured (its mind strategy failed, or the claim
    # index is out of step): its rank is `unknown`, never a judged miss.
    unavailable: bool = False


@dataclass
class AnalyseGaps:
    gaps: GapStore
    books: GrowthBooks
    store: GapAnalysisStore
    log: SearchLog
    judge_search: SearchAndJudge
    # `dense`, `lexical`, `sparse`, built as the search builds them.
    base_strategies: Callable[[], list[RetrievalStrategy]]
    # `concept` and `claim` (spec 6.3), out of every search configuration.
    mind_strategies: Callable[[], list[RetrievalStrategy]]
    prepare_query: Callable[[str], Query]
    hydrator: PassageHydrator
    defaults: ReplayDefaults
    active: SearchConfigSource
    # The cross-encoder, loaded on the first rerank path and kept.
    reranker: Callable[[], Reranker]
    # Brings the claim index in step with `claim`; reports only its count.
    sync_claims: Callable[[], dict]
    diary: GrowthDiary
    now: Callable[[], datetime]
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, judge: RelevanceJudge, budget: LlmBudget, *,
                 max_questions: int = 3, job_id: str | None = None) -> dict:
        """`budget` is keyed by the job id (`job_id` defaults to it)."""
        job_id = job_id or budget.cycle_id
        out: dict = {"claim_sync": None, "analysed": [], "skipped": 0, "failed": {},
                     "budget": {"limit": budget.limit, "used": 0}}
        analyses: list[dict] = []
        self._cache = CachingHydrator(self.hydrator)
        self._judge_failures = 0
        self._loaded_reranker = None
        # Mind strategies the whole run cannot measure (a failed claim sync).
        self._down: dict[str, str] = {}
        self.progress.plan(list(STAGES))
        try:
            self._sync(out)
            self._analyse_all(judge, budget, max_questions, job_id, out, analyses)
            self.progress.begin_stage(STAGES[2])
            try:
                out["summary"] = summarise(self.store.latest())
                out["run_summary"] = summarise(analyses)
            finally:
                self.progress.end_stage()
        except (AnnotatorUnavailable, JobCancelled) as exc:
            out["budget"]["used"] = self._used(budget)
            exc.partial = out
            raise
        out["budget"]["used"] = self._used(budget)
        if not out["failed"]:
            del out["failed"]
        return out

    @staticmethod
    def _used(budget: LlmBudget) -> int:
        try:
            return budget.used()
        except Exception as exc:                                  # noqa: BLE001
            log.warning("gap analysis: budget not read: %s", exc)
            return 0

    # --- stage 1 ----------------------------------------------------------

    def _sync(self, out: dict) -> None:
        sync = self.sync_claims
        if hasattr(sync, "progress"):
            # Report to this job (and read its cancel), not the container's reporter.
            sync = copy.copy(sync)
            sync.progress = self.progress
        self.progress.begin_stage(STAGES[0])
        try:
            out["claim_sync"] = sync()
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("gap analysis: claim vectors not synced: %s", exc)
            out["claim_sync"] = f"failed: {_message(exc)}"
            # An index out of step with `claim` would measure a stale mind.
            self._down["claim"] = f"claim vectors not synced: {_message(exc)}"
        finally:
            self.progress.end_stage()

    # --- stage 2 ----------------------------------------------------------

    def _analyse_all(self, judge: RelevanceJudge, budget: LlmBudget, max_questions: int,
                     job_id: str, out: dict, analyses: list[dict]) -> None:
        params, version = self.active.current()
        gaps = self.gaps.measured(ANALYSED_STATES)
        last = {g.id: self.store.last(g.id) for g in gaps}
        # The store's order is the queue priority; never analysed first, stably.
        ordered = sorted(gaps, key=lambda g: last[g.id] is not None)
        self.progress.begin_stage(STAGES[1], total=len(ordered))
        try:
            for gap in ordered:
                self.progress.detail(f"gap {gap.id}: {gap.label[:60]}")
                try:
                    entry = self._gap(gap, last[gap.id], params, version, judge, budget,
                                      max_questions, job_id)
                except BudgetExhausted:
                    out["budget_exhausted"] = True
                    break
                except _NoQuestions:
                    out.setdefault("no_questions", []).append(gap.id)
                    self.progress.advance()
                    continue
                except (AnnotatorUnavailable, JobCancelled):
                    raise
                except Exception as exc:                          # noqa: BLE001
                    log.warning("gap analysis: gap %s not analysed: %s", gap.id, exc)
                    out["failed"][gap.id] = _message(exc)
                    if isinstance(exc, _JudgeFailed):
                        self._judge_failures += 1
                        if self._judge_failures >= _MAX_JUDGE_FAILURES_IN_A_ROW:
                            raise AnnotatorUnavailable(
                                f"{self._judge_failures} gaps in a row failed to judge "
                                f"(last: gap {gap.id}: {_message(exc)})") from exc
                    self.progress.advance()
                    continue
                if entry is None:
                    out["skipped"] += 1
                else:
                    out["analysed"].append(gap.id)
                    analyses.append(entry)
                    # A gap done (with or without the judge) ends a failure streak.
                    self._judge_failures = 0
                self.progress.advance()
        finally:
            self.progress.end_stage()

    def _gap(self, gap: GapSummary, last, params: SearchParams, version: int | None,
             judge: RelevanceJudge, budget: LlmBudget, max_questions: int,
             job_id: str) -> dict | None:
        """The saved analysis (`id, gap_id, stage, rows`), or None when skipped
        (its mark unchanged and younger than a week); `_NoQuestions` when the
        gap has none."""
        members = self.gaps.questions(gap.id)
        chosen = members[:max_questions]
        if not chosen:
            raise _NoQuestions()
        books = self.books.gap_books(gap.id)
        stage = analysis_stage(books[0][1] if books else None)
        mark = fingerprint(version, [m.record.question for m in chosen],
                           [(b, p or "") for b, p in books])
        if not is_due(last, mark, self.now()):
            return None
        norms = [self._norm(m) for m in chosen]
        verdicts = self._verdicts(gap.id, members, norms)
        rows: list[dict] = []
        warnings: list[str] = []
        unavailable: set[str] = set()
        judged = 0
        for member, norm in zip(chosen, norms):
            self.progress.advance(0)                              # a cancel point
            question = member.record.question
            captured, deep, took, down = self._capture(question, warnings)
            paths = self._paths(question, captured, took, params, warnings, down)
            unavailable |= {n for n, p in paths.items() if p.unavailable}
            tops = {n: p.top for n, p in paths.items()}
            # A key with no text to show the judge would take a slot every run.
            silent = self._unhydratable(tops, verdicts.get(norm, {}))
            for chunk in to_judge(tops, verdicts.get(norm, {}), exclude=silent):
                if budget.remaining() <= 0:
                    raise BudgetExhausted(f"budget exhausted: {budget.limit} LLM calls")
                if self._judge(question, chunk, paths, gap.id, judge, budget, job_id):
                    judged += 1
                verdicts = self._verdicts(gap.id, members, norms)
            rows += self._rows(question, norm, paths, deep, verdicts.get(norm, {}))
        summary = {"questions": len(chosen), "served_by": served_by(rows), "judged": judged,
                   "warnings": warnings, "unavailable": sorted(unavailable)}
        if unavailable:
            # A partial analysis is kept (the other paths are measured) under a
            # mark the next run never computes: the gap is due again tomorrow.
            mark = fingerprint(version, [m.record.question for m in chosen],
                               [(b, p or "") for b, p in books],
                               unavailable=tuple(unavailable))
        analysis_id = self.store.save(job_id, gap.id, stage, mark, version,
                                      [[b, p] for b, p in books], summary, rows)
        self.diary.write(job_id, analysis_events,
                         [{"gap_id": gap.id, "stage": stage, "served_by": summary["served_by"]}])
        return {"id": analysis_id, "gap_id": gap.id, "stage": stage, "rows": rows}

    @staticmethod
    def _norm(member: GapQuestion) -> str:
        return member.record.question_norm or normalise_question(member.record.question)

    def _verdicts(self, gap_id: int, members: list[GapQuestion],
                  norms: list[str]) -> dict[str, dict[Key, str]]:
        verdicts = self.log.passage_verdicts(norms)
        lend_evidence(self.gaps, self.log, gap_id, members, verdicts)
        return verdicts

    def _capture(self, question: str, warnings: list[str]
                 ) -> tuple[dict[str, list[list]], list[Key], dict[str, int], set[str]]:
        """Each strategy's ranking (150 deep) against one prepared query, its
        time, dense's whole ranking as keys (for `deep_rank`), and the mind
        strategies that could not answer (failed, or down for the run)."""
        query = self.prepare_query(question)
        captured: dict[str, list[list]] = {}
        took: dict[str, int] = {}
        down: set[str] = set()
        mind = {s.name: s for s in self.mind_strategies()}
        for strategy in [*self.base_strategies(), *mind.values()]:
            if strategy.name in self._down:
                warnings.append(f"{strategy.name}: {self._down[strategy.name]}")
                captured[strategy.name] = []
                took[strategy.name] = 0
                down.add(strategy.name)
                continue
            started = time.perf_counter()
            try:
                captured[strategy.name] = capture(
                    [("q", question)], [strategy], lambda _text: query,
                    limit=CAPTURE_LIMIT)["q"][strategy.name]
            except JobCancelled:
                raise
            except Exception as exc:                              # noqa: BLE001
                if strategy.name not in mind:
                    raise GapFailed(f"{strategy.name}: {_message(exc)}") from exc
                warnings.append(f"{strategy.name}: {_message(exc)}")
                captured[strategy.name] = []
                down.add(strategy.name)
            took[strategy.name] = int((time.perf_counter() - started) * 1000)
        deep = [(row[0], row[1]) for row in captured.get("dense", [])]
        return captured, deep, took, down

    def _paths(self, question: str, captured: dict[str, list[list]], took: dict[str, int],
               params: SearchParams, warnings: list[str],
               down: set[str] = frozenset()) -> dict[str, _Path]:
        """A path whose mind strategy is down is unavailable, the active one
        with it added too (replaying it would only repeat `active`)."""
        paths: dict[str, _Path] = {}
        for name in PATHS:
            if name in down or MIND_ADDED.get(name) in down:
                paths[name] = _Path([], True, took.get(MIND_ADDED.get(name, name), 0),
                                    unavailable=True)
                continue
            if name in captured:
                rows = captured[name]
                paths[name] = _Path([(r[0], r[1]) for r in rows[:TOP]], not rows,
                                    took.get(name, 0))
                continue
            strategies = tuple(params.strategies)
            weights = params.weight_map()
            defaults, reranker = self.defaults, None
            if name in RERANK_PATHS:
                defaults = replace(self.defaults, rerank_candidates=RERANK_PATHS[name])
                if self._loaded_reranker is None:
                    self._loaded_reranker = self.reranker()
                reranker = self._loaded_reranker
            elif name in MIND_ADDED:
                added = MIND_ADDED[name]
                strategies = strategies + (added,)
                weights = {**weights, added: 1.0}
            paths[name] = self._fused(question, captured, took, strategies, weights,
                                      params, defaults, reranker, name, warnings)
        return paths

    def _fused(self, question: str, captured: dict, took: dict[str, int],
               strategies: tuple[str, ...], weights: dict[str, float],
               params: SearchParams, defaults: ReplayDefaults, reranker, name: str,
               warnings: list[str]) -> _Path:
        """The real search over the capture. Its time is the replay's plus the
        slowest strategy's capture (production runs them side by side)."""
        search = replay_search(captured, strategies, defaults, self._cache, weights=weights,
                               rrf_k=params.rrf_k, sparse_floor=params.sparse_min_top_score,
                               reranker=reranker)
        started = time.perf_counter()
        try:
            passages, _, warned = search(question, Filters(), top=TOP)
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            raise GapFailed(f"{name}: {_message(exc)}") from exc
        replayed = int((time.perf_counter() - started) * 1000)
        warnings += [f"{name}: {w}" for w in warned]
        top = [(p.fragment.book_id, p.fragment.path) for p in passages[:TOP]]
        slowest = max((took.get(s, 0) for s in strategies), default=0)
        return _Path(top, not top, replayed + slowest)

    def _unhydratable(self, tops: dict[str, list[Key]], verdicts: dict[Key, str]) -> set[Key]:
        """The unjudged keys of the tops the hydrator has no text for (a
        fragment gone since the search, say): never sent to the judge."""
        keys = list(dict.fromkeys(
            (b, p) for top in tops.values() for b, p in top[:TOP] if (b, p) not in verdicts))
        if not keys:
            return set()
        hydrated = self._cache.hydrate([passage_key(b, p) for b, p in keys])
        return {k for k in keys if passage_key(*k) not in hydrated}

    def _judge(self, question: str, chunk: list[Key], paths: dict[str, _Path], gap_id: int,
               judge: RelevanceJudge, budget: LlmBudget, job_id: str) -> bool:
        """Whether the judge was called (a chunk with no text is not)."""
        hydrated = self._cache.hydrate([passage_key(b, p) for b, p in chunk])
        passages = [Passage(fragment=h.fragment, score=0.0, book_title=h.book_title,
                            author_names=h.author_names, url=h.url)
                    for key in (passage_key(b, p) for b, p in chunk)
                    if (h := hydrated.get(key)) is not None]
        if not passages:
            return False
        keys = set(chunk)
        params = {"analysis": job_id, "gap": gap_id,
                  "paths": [n for n in PATHS if keys & set(paths[n].top)]}
        try:
            result = self.judge_search.judge_passages(question, params, ORIGIN, passages,
                                                      judge, budget)
        except (BudgetExhausted, AnnotatorUnavailable, JobCancelled):
            raise
        except Exception as exc:                                  # noqa: BLE001
            raise _JudgeFailed(f"judge: {_message(exc)}") from exc
        if result.judgement is None:
            raise GapFailed("judgement not recorded (search log unavailable)")
        self._judge_failures = 0
        return True

    @staticmethod
    def _rows(question: str, norm: str, paths: dict[str, _Path], deep: list[Key],
              verdicts: dict[Key, str]) -> list[dict]:
        by_path = {}
        for name in PATHS:
            path = paths[name]
            rank = UNKNOWN if path.unavailable else first_relevant(path.top, verdicts)
            row = {"question": question, "question_norm": norm, "path": name,
                   "rank": rank, "deep_rank": None, "unavailable": path.unavailable,
                   "empty": path.empty, "took_ms": path.took_ms,
                   "top": [[b, p] for b, p in path.top]}
            if name == "dense":
                row["deep_rank"] = next(
                    (i for i, key in enumerate(deep, start=1)
                     if verdicts.get(key) in ("relevant", "client")), None)
            by_path[name] = row
        found = causes(question, by_path)
        for row in by_path.values():
            row["causes"] = list(found)
        return list(by_path.values())

