"""The tuning grid, hits, net wins and acceptance. Pure functions over data."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, replace

from domain.retrieval.search_config import MAX_WEIGHT, SearchParams

WEIGHT_STEP = 0.2
RRF_KS = (30, 60, 90)
TOP = 8
RELEVANT_MARKS = ("relevant", "client")
# How far below the active's gold MRR a candidate may fall and still pass.
GOLD_MRR_TOLERANCE = 0.01

GoldRanks = dict[str, int | None]


@dataclass(frozen=True)
class MeasureQuestion:
    id: str
    question: str
    kind: str  # "gold" | "gap" | "served"
    norm: str = ""
    expect: dict | None = None
    anchor_books: tuple[int, ...] = ()
    gap_id: int | None = None
    gap_state: str | None = None


@dataclass(frozen=True)
class Scored:
    params: SearchParams
    net: int
    gold_mrr: float


def grid(active: SearchParams) -> list[SearchParams]:
    """Every configuration one step around `active`, `active` itself left out."""
    names, weights = active.strategies, active.weight_map()
    ks = sorted({*RRF_KS, active.rrf_k})
    seen, out = {active.key()}, []

    def keep(p: SearchParams) -> None:
        if p.key() not in seen:
            seen.add(p.key())
            out.append(p)

    for size in range(1, len(names) + 1):
        for subset in itertools.combinations(names, size):
            if size == 1:
                # One list alone: neither its weight nor k changes its order.
                keep(replace(active, strategies=subset))
                continue
            steps = [sorted({min(MAX_WEIGHT, max(0.0, round(weights.get(n, 1.0) + d, 4)))
                             for d in (-WEIGHT_STEP, 0.0, WEIGHT_STEP)}) for n in subset]
            for k in ks:
                for combo in itertools.product(*steps):
                    keep(SearchParams.of(subset, {**weights, **dict(zip(subset, combo))},
                                         k, active.sparse_min_top_score,
                                         active.rerank_candidates))
    return out


def family(p: SearchParams) -> list[SearchParams]:
    """Every non-empty subset of `p.strategies`, same weights and k."""
    return [replace(p, strategies=subset)
            for size in range(1, len(p.strategies) + 1)
            for subset in itertools.combinations(p.strategies, size)]


def distance(a: SearchParams, b: SearchParams) -> int:
    """How far two configurations are: strategies swapped in or out, weights
    changed among the strategies both use, and a changed `rrf_k`."""
    wa, wb = a.weight_map(), b.weight_map()
    moved = set(a.strategies) ^ set(b.strategies)
    moved |= {n for n in set(a.strategies) & set(b.strategies)
              if wa.get(n, 1.0) != wb.get(n, 1.0)}
    return len(moved) + (a.rrf_k != b.rrf_k)


def is_hit(q: MeasureQuestion, rank: int | None, top_keys: list[tuple[int, str]],
           verdicts: dict[tuple[int, str], str]) -> bool:
    """A gold question hits when its expected passage ranks in the top; any
    other one when a relevant (or client-marked) passage is in the top."""
    if q.kind == "gold":
        return rank is not None and rank <= TOP
    return any(verdicts.get(key) in RELEVANT_MARKS for key in top_keys[:TOP])


def compare(active_hits: dict[str, bool],
            candidate_hits: dict[str, bool]) -> tuple[int, list[str], list[str]]:
    """Net wins, the ids only the candidate hits and the ids only the active hits."""
    ids = set(active_hits) | set(candidate_hits)
    only_candidate = sorted(i for i in ids
                            if candidate_hits.get(i, False) and not active_hits.get(i, False))
    only_active = sorted(i for i in ids
                         if active_hits.get(i, False) and not candidate_hits.get(i, False))
    return len(only_candidate) - len(only_active), only_candidate, only_active


def _mrr(ranks: GoldRanks) -> float:
    return sum(1 / r for r in ranks.values() if r) / len(ranks)


def gold_rejection(degradation_active: int | None, degradation_candidate: int | None,
                   active_ranks: GoldRanks, candidate_ranks: GoldRanks) -> list[str]:
    """Every gold reason to reject the candidate; judging never changes one
    (a gold hit is a rank, not a verdict).

    The family degradation tables compare each configuration with its own
    smaller members, never the candidate with the active, so the gold is
    also compared pairwise: the candidate may not lose more top-1 gold hits
    than it gains, nor fall more than `GOLD_MRR_TOLERANCE` below the
    active's gold MRR. An empty gold set passes (None degradation on both
    sides, no ranks).
    """
    if (degradation_active is None) != (degradation_candidate is None):
        raise ValueError("degradation must be None on both sides or on neither")
    reasons: list[str] = []
    if degradation_active is not None and degradation_candidate > degradation_active:
        reasons.append(f"degradation {degradation_candidate} > {degradation_active}")
    if not active_ranks:
        return reasons
    ids = set(active_ranks) | set(candidate_ranks)
    lost1 = sum(1 for i in ids if active_ranks.get(i) == 1 and candidate_ranks.get(i) != 1)
    gained1 = sum(1 for i in ids if candidate_ranks.get(i) == 1 and active_ranks.get(i) != 1)
    if lost1 > gained1:
        reasons.append(f"gold top-1 lost: {lost1} lost, {gained1} gained")
    active_mrr, candidate_mrr = _mrr(active_ranks), _mrr(candidate_ranks)
    if candidate_mrr < active_mrr - GOLD_MRR_TOLERANCE:
        reasons.append(f"gold mrr dropped: {candidate_mrr:.3f} < {active_mrr:.3f}")
    return reasons


def acceptance(net: int, min_net_wins: int, degradation_active: int | None,
               degradation_candidate: int | None, closed_lost: list[str],
               gold_active: GoldRanks | None = None,
               gold_candidate: GoldRanks | None = None) -> tuple[bool, list[str]]:
    """Accepted when the net wins reach the minimum, the gold rejects nothing
    (`gold_rejection`) and no question of a closed gap is lost."""
    reasons: list[str] = []
    if net < min_net_wins:
        reasons.append(f"net wins {net} < {min_net_wins}")
    reasons += gold_rejection(degradation_active, degradation_candidate,
                              gold_active or {}, gold_candidate or {})
    if closed_lost:
        reasons.append(f"closed gap questions lost: {', '.join(closed_lost)}")
    return not reasons, reasons


def rank_scored(scored: list[Scored], active: SearchParams) -> list[Scored]:
    """Best first: net wins, then gold MRR, then the nearest to the active.
    The sort is stable, so callers pass candidates in `grid()` order and the
    earlier grid entry wins a full tie."""
    return sorted(scored, key=lambda s: (-s.net, -s.gold_mrr, distance(active, s.params)))
