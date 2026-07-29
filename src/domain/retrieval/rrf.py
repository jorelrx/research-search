"""Reciprocal Rank Fusion across strategy rankings.

RRF combines rankings without requiring the scores to be comparable — Qdrant's
dense score and its sparse score live on different scales, which is why
summing raw scores does not work.
"""
from __future__ import annotations

from .result import Result


def _best_per_key(results: list[Result]) -> list[Result]:
    """Collapse several windows of the same fragment onto its best occurrence.

    The index holds one point per window, but the payload carries the PARENT
    fragment key — so one list can bring the same parent several times.
    Summing the contributions would favour long fragments, which have more
    windows and therefore more lottery tickets. Keeping only the first
    occurrence makes the parent worth the rank of its best window, which is
    the standard behaviour for parent-document retrieval.

    The list arrives sorted by relevance, so the first one is the best.
    """
    seen: set[str] = set()
    collapsed: list[Result] = []
    for result in results:
        if result.key in seen:
            continue
        seen.add(result.key)
        collapsed.append(result)
    return collapsed


def fuse(lists: dict[str, list[Result]], weights: dict[str, float],
         k: int, cutoff: int = 40) -> list[tuple[str, float, dict[str, float]]]:
    """Returns [(key, fused_score, {strategy: raw_score}), …] sorted."""
    accumulated: dict[str, float] = {}
    detail: dict[str, dict[str, float]] = {}

    for strategy, results in lists.items():
        weight = weights.get(strategy, 1.0)
        for position, result in enumerate(_best_per_key(results), start=1):
            key = result.key
            accumulated[key] = accumulated.get(key, 0.0) + weight / (k + position)
            detail.setdefault(key, {})[strategy] = result.score

    ordered = sorted(accumulated.items(), key=lambda pair: pair[1], reverse=True)
    return [(key, score, detail[key]) for key, score in ordered[:cutoff]]
