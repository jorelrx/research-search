"""Does the concept route already reach the passage the judge marked relevant?

For a misranked gap, the judge found a relevant passage that the search ranked
badly. If a concept the question names has a claim sitting in that very
passage, the concept route (`/concepts/search` -> `/positions`) reaches it, and
a `resolve_concepts` run (which merges duplicate concepts) may help. The check
is in-process and calls no model; the job it may enqueue is the only spender,
and at most one is queued per call.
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
        reached: list[int] = []
        for gap in targets:
            if gap.diagnosis != "misranked":
                continue
            evidence = self.gaps.evidence(gap.id)
            relevant = {split_passage_key(k) for k in evidence.get("relevant", [])}
            if not relevant or evidence.get("concept_route"):
                continue
            checked += 1
            self.progress.detail(f"gap {gap.id}")
            try:
                if self._check(gap.id, relevant, max_questions):
                    reached.append(gap.id)
            except Exception:
                log.exception("concept route failed for gap %s", gap.id)
                failed += 1
        return {"checked": checked, "reached": reached, "failed": failed,
                "resolve_job_id": self._enqueue_resolve(reached)}

    def _check(self, gap_id: int, relevant: set[tuple[int, str]],
               max_questions: int) -> bool:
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
                    self.gaps.add_evidence(gap_id, {"concept_route": True,
                                                    "concept_id": concept["id"],
                                                    "concept_question": q})
                    return True
        return False

    def _enqueue_resolve(self, reached: list[int]) -> str | None:
        if not reached:
            return None
        if self.jobs.list_jobs(1, state=JobState.QUEUED, kind=JobKind.RESOLVE_CONCEPTS):
            return None
        return self.jobs.enqueue(JobKind.RESOLVE_CONCEPTS, None,
                                 {"growth": True, "gaps": reached})
