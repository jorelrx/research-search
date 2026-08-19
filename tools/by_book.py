"""The evaluation, cut by book.

`tools/evaluate.py` answers "does adding a method cost a hit?" over the whole
gold set. That average hides two things by construction: which book search
serves badly, and which ingested books nothing is measuring at all. This module
answers both.

It reports counts alongside rates on purpose. Per book the sample is small —
around 15 questions, a standard error near 12pp — which is enough to separate a
broken book from a healthy one and not enough to separate 80% from 85%. Showing
`7/12 (58%)` says that; showing `58%` does not.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Coverage:
    measured: list[int]   # ingested and covered by the gold set
    uncovered: list[int]  # ingested, no gold file — the work queue
    orphaned: list[int]   # gold file, not ingested — questions that cannot hit


def coverage(ingested: set[int], covered: set[int]) -> Coverage:
    return Coverage(
        measured=sorted(ingested & covered),
        uncovered=sorted(ingested - covered),
        orphaned=sorted(covered - ingested),
    )


@dataclass(frozen=True)
class Score:
    n: int
    top1: int
    top3: int
    recall: int
    mrr: float


def score(query_ids: list[str], ranks: dict[str, int | None]) -> Score:
    """One book's numbers, from the run's ranks restricted to its questions."""
    found = [ranks[qid] for qid in query_ids if ranks.get(qid)]
    total = len(query_ids)
    return Score(
        n=total,
        top1=sum(1 for rank in found if rank == 1),
        top3=sum(1 for rank in found if rank <= 3),
        recall=len(found),
        mrr=(sum(1 / rank for rank in found) / total) if total else 0.0,
    )


# A configuration that adds a stage on top of the same fan-out is not what a
# plain `acervo search` runs, so these keys disqualify an entry from being the
# production one even when its `strategies` match.
_EXTRA_STAGES = ("rerank", "weights", "sparse_floor", "rerank_floor")


def production_config(configs: list[dict],
                      strategies: str) -> tuple[dict, str | None]:
    """The enumerated configuration that matches what actually ships.

    Read from `settings().strategies` rather than a flag in `CONFIGS`, because
    a flag drifts: the one that used to live there marked `all` long after
    `dense,lexical` became the default.
    """
    wanted = {name.strip() for name in strategies.split(",") if name.strip()}
    for config in configs:
        if set(config["strategies"]) != wanted:
            continue
        if any(key in config for key in _EXTRA_STAGES):
            continue
        return config, None

    clean = [config for config in configs
             if not any(key in config for key in _EXTRA_STAGES)]
    widest = max(clean or configs, key=lambda c: len(c["strategies"]))
    return widest, (
        f"STRATEGIES is {strategies!r}, which the ablation does not enumerate; "
        f"the per-book sections below measure {widest['name']!r} instead")
