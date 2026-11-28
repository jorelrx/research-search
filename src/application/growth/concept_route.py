"""Does the concept route already reach the passage the judge marked relevant?

For a misranked gap, the judge found a relevant passage that the search ranked
badly. If a concept the question names has a claim sitting in that very
passage, the concept route (`/concepts/search` -> `/positions`) reaches it, and
a `resolve_concepts` run (which merges duplicate concepts) may help. The check
is in-process and calls no model.

The one `resolve_concepts` job it enqueues (at most one per call, none if one is
already queued) spends LLM outside the cycle budget, like `growth_mind`: mind
jobs have no cap of their own. A gap is marked `concept_route` only once that
job is queued (or was already), so a failed enqueue never hides a gap for good.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from domain.annotation.concept_search import EmptyConceptQuery
from domain.growth.gaps import GapSummary
from domain.growth.ports import GapStore
from domain.growth.records import split_passage_key
from domain.jobs.job import JobKind, JobState
from domain.jobs.ports import JobStore
from shared.contracts.progress import NullProgress, ProgressReporter

log = logging.getLogger(__name__)

MAX_CONCEPTS = 3
POSITIONS_LIMIT = 500


@dataclass
class ConceptRoute:
    find_concepts: Callable[[str, int], tuple[list[dict], list[str]]]
    positions: Callable[[int, int], list[dict]]
    gaps: GapStore
    jobs: JobStore
    progress: ProgressReporter = NullProgress()

    def __call__(self, targets: list[GapSummary], max_questions: int) -> dict:
        checked = failed = 0
        found: list[tuple[int, dict]] = []
        for gap in targets:
            if gap.diagnosis != "misranked":
                continue
            try:
                evidence = self.gaps.evidence(gap.id)
                relevant = {split_passage_key(k) for k in evidence.get("relevant", [])}
                if not relevant or evidence.get("concept_route"):
                    continue
                checked += 1
                self.progress.detail(f"gap {gap.id}")
                patch = self._check(gap.id, relevant, max_questions)
            except Exception:
                log.exception("concept route failed for gap %s", gap.id)
                failed += 1
                continue
            if patch:
                found.append((gap.id, patch))
        job_id, queued = self._ensure_resolve([g for g, _ in found])
        reached: list[int] = []
        if queued:
            for gap_id, patch in found:
                try:
                    self.gaps.add_evidence(gap_id, patch)
                except Exception:
                    log.exception("concept route evidence failed for gap %s", gap_id)
                    failed += 1
                    continue
                reached.append(gap_id)
        return {"checked": checked, "reached": reached, "failed": failed,
                "resolve_job_id": job_id}

    def _check(self, gap_id: int, relevant: set[tuple[int, str]],
               max_questions: int) -> dict | None:
        for question in self.gaps.questions(gap_id)[:max_questions]:
            q = question.record.question
            try:
                concepts, _ = self.find_concepts(q, MAX_CONCEPTS)
            except EmptyConceptQuery:
                continue
            for concept in concepts:
                keys = {(g["book_id"], c["path"])
                        for g in self.positions(concept["id"], POSITIONS_LIMIT)
                        for c in g["claims"]}
                if keys & relevant:
                    return {"concept_route": True, "concept_id": concept["id"],
                            "concept_question": q}
        return None

    def _ensure_resolve(self, reached: list[int]) -> tuple[str | None, bool]:
        """(new job id or None, whether a resolve job is now queued)."""
        if not reached:
            return None, False
        try:
            if self.jobs.list_jobs(1, state=JobState.QUEUED, kind=JobKind.RESOLVE_CONCEPTS):
                return None, True
            job_id = self.jobs.enqueue(JobKind.RESOLVE_CONCEPTS, None,
                                       {"growth": True, "gaps": reached})
        except Exception:
            log.exception("could not queue resolve_concepts")
            return None, False
        return job_id, True
