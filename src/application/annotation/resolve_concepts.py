"""Use case: merge concepts that name the same notion across books.

Annotation resolves a concept only by its normalised label, so "Duration" and
"Real duration" stay two concepts and the books never meet. Here every label
is compared with its vector neighbours: a pair scoring at least `merge_score`
merges on the score alone, a pair in `[judge_min, merge_score)` goes to the
`ConceptJudge` (once per prompt version: every verdict is recorded, `distinct`
included), and the judge's `broader`/`related` become links between concepts
that stay apart. The concept that survives a merge is `canonical()`'s pick.
"""
from __future__ import annotations

from typing import Callable

from domain.annotation.ports import ConceptJudge, ConceptNeighbours, ConceptStore
from domain.annotation.resolution import (
    ConceptLabel, ConceptPair, canonical, reoriented, same_label_pt_pairs,
)
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

_STAGES = ["1/2 concept vectors", "2/2 resolve"]
_MAX_FAILED_BATCHES_IN_A_ROW = 3

OnMerge = Callable[[ConceptLabel, ConceptLabel, float, str], None]


class ResolveConcepts:
    def __init__(self, store: ConceptStore, neighbours: ConceptNeighbours,
                 judge: ConceptJudge, k: int = 8, judge_min: float = 0.80,
                 merge_score: float = 0.92, batch_max: int = 20,
                 progress: ProgressReporter | None = None) -> None:
        self.store = store
        self.neighbours = neighbours
        self.judge = judge
        self.k = k
        self.judge_min = judge_min
        self.merge_score = merge_score
        self.batch_max = batch_max
        self.progress = progress if progress is not None else NullProgress()

    def __call__(self, dry_run: bool = False,
                 on_merge: OnMerge | None = None, ask_judge: bool = True) -> dict:
        """Returns the run's counters. `dry_run` decides everything and merges
        or links nothing; it does record the judge's verdicts
        (`concept_judgement` is a cache of answers, not of decisions), so the
        real run that follows applies them without asking again. The label
        vectors are synced either way: a derived index the decision needs. `on_merge(kept, gone, score,
        method)` hears every merge, written or not — the measuring tool reads
        the decisions through it. With `ask_judge=False` no pair goes to the
        judge and no verdict is recorded: the pairs that would have gone are
        counted in `pending_judge` (verdicts already recorded still apply).

        Two kinds of pair: label-vector neighbours scoring at least
        `judge_min`, and concepts with the same Portuguese label
        (`same_label_pt_pairs`, scored by `similarity`). A pair of the second
        kind never merges on the label alone: it merges by vector at
        `merge_score` like any other, and below that goes to the judge even
        under `judge_min`."""
        labels = self.store.labels()
        by_id = {label.id: label for label in labels}
        counters = {"concepts_before": len(labels), "concepts_after": len(labels),
                    "merged_vector": 0, "merged_judge": 0, "linked": 0,
                    "distinct": 0, "judged_pairs": 0,
                    "multi_book_before": sum(1 for l in labels if l.books >= 2),
                    "multi_book_after": None, "label_pt_pairs": 0,
                    "pending_judge": 0}
        gone: set[int] = set()

        def merge(a: ConceptLabel, b: ConceptLabel, score: float, method: str) -> None:
            kept, away = canonical(a, b)
            if not dry_run:
                self.store.merge(away.id, kept.id, method, score,
                                 self.judge.prompt_version if method == "judge" else "")
            gone.add(away.id)
            counters["merged_" + method] += 1
            counters["concepts_after"] -= 1
            if on_merge is not None:
                on_merge(kept, away, score, method)

        self.progress.plan(_STAGES)
        self.progress.begin_stage(_STAGES[0])
        try:
            self.neighbours.sync(labels)
        finally:
            self.progress.end_stage()

        pairs = self._pairs(labels, by_id, counters)
        self.progress.begin_stage(_STAGES[1], total=len(pairs))
        try:
            judged = self.store.judged(self.judge.prompt_version)
            to_judge: list[ConceptPair] = []
            for pair in pairs:
                if pair.a.id in gone or pair.b.id in gone:
                    pass
                elif pair.score >= self.merge_score:
                    merge(pair.a, pair.b, pair.score, "vector")
                else:
                    key = tuple(sorted((pair.a.key, pair.b.key)))
                    if key in judged:
                        # Answered before (by a preview, or a run that
                        # stopped): apply it, no call, no new record.
                        verdict = reoriented(judged[key], pair.a.key > pair.b.key)
                        self._apply(pair, verdict, gone, merge, counters, dry_run,
                                    record=False)
                    else:
                        to_judge.append(pair)
                self.progress.advance()
            if ask_judge:
                self._judge_all(to_judge, gone, merge, counters, dry_run)
            else:
                counters["pending_judge"] = len(to_judge)
        finally:
            self.progress.end_stage()

        if not dry_run:
            counters["multi_book_after"] = sum(
                1 for l in self.store.labels() if l.books >= 2)
        return counters

    def _pairs(self, labels: list[ConceptLabel], by_id: dict[int, ConceptLabel],
               counters: dict) -> list[ConceptPair]:
        """Every neighbour pair and every same-`label_pt` pair once, best
        score first, so the surest merges happen before anything is sent to
        the judge."""
        best: dict[tuple[int, int], float] = {}
        same_pt = same_label_pt_pairs(labels)
        counters["label_pt_pairs"] = len(same_pt)
        best.update(self.neighbours.similarity(same_pt) if same_pt else {})
        for label in labels:
            for other, score in self.neighbours.neighbours(
                    label.id, self.k, self.judge_min):
                if other not in by_id or other == label.id:
                    continue
                key = (min(label.id, other), max(label.id, other))
                best[key] = max(score, best.get(key, score))
        ordered = sorted(best.items(), key=lambda item: (-item[1], item[0]))
        return [ConceptPair(by_id[a], by_id[b], score) for (a, b), score in ordered]

    def _judge_all(self, pairs: list[ConceptPair], gone: set[int], merge,
                   counters: dict, dry_run: bool) -> None:
        failed_in_a_row = 0
        batches = (len(pairs) + self.batch_max - 1) // self.batch_max
        for number, start in enumerate(range(0, len(pairs), self.batch_max), 1):
            batch = [p for p in pairs[start:start + self.batch_max]
                     if p.a.id not in gone and p.b.id not in gone]
            if not batch:
                continue
            # The stage's count is spent on the pair scan; the judge, which
            # is where the time goes, shows up as the stage's detail.
            self.progress.detail(f"judge batch {number}/{batches} "
                                 f"({len(pairs)} pairs)")
            asked = {(p.a.id, p.b.id): p for p in batch}
            try:
                verdicts = self.judge.judge(batch)
            except (AnnotatorUnavailable, JobCancelled):
                raise
            except Exception as exc:  # noqa: BLE001 - one bad batch must not stop the run
                failure: object = exc
                answered = 0
            else:
                answered = 0
                for verdict in verdicts:
                    pair = asked.pop((verdict.a_id, verdict.b_id), None)
                    if pair is None:
                        continue  # a pair it was not asked about, or a repeat
                    answered += 1
                    self._apply(pair, verdict.verdict, gone, merge, counters, dry_run)
                failure = None if answered else "no verdict returned"
            counters["judged_pairs"] += answered
            if failure is None:
                failed_in_a_row = 0
                continue
            failed_in_a_row += 1
            if failed_in_a_row >= _MAX_FAILED_BATCHES_IN_A_ROW:
                message = (f"{failed_in_a_row} judge batches failed in a row; "
                           f"last error: {failure}")
                if isinstance(failure, Exception):
                    raise AnnotatorUnavailable(message) from failure
                raise AnnotatorUnavailable(message)

    def _apply(self, pair: ConceptPair, verdict: str, gone: set[int], merge,
               counters: dict, dry_run: bool, record: bool = True) -> None:
        a, b = pair.a, pair.b
        if verdict == "same":
            if a.id not in gone and b.id not in gone:
                merge(a, b, pair.score, "judge")
        elif verdict in ("broader", "narrower", "related"):
            # A merge earlier in the same judge batch may have taken one side
            # away: its row is deleted, and the judge said nothing about the
            # survivor. No link; the verdict is still recorded below.
            if a.id not in gone and b.id not in gone:
                general, specific = (a, b) if verdict != "narrower" else (b, a)
                kind = "related" if verdict == "related" else "broader"
                if not dry_run:
                    self.store.link(general.id, specific.id, kind)
                counters["linked"] += 1
        else:
            counters["distinct"] += 1
        if record:
            self.store.record_verdict(a.key, b.key, verdict, self.judge.prompt_version)
