"""Pure arithmetic over questions and gap centroids."""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from domain.growth.records import SearchRecord


# Trailing sentence punctuation does not make another question: "O que é a
# ética?" and "O que é a ética" are one. NFKC already turns "…" into "...".
_TRAILING = "?!.… "


def normalise_question(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split()).rstrip(_TRAILING)


def cosine(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


@dataclass(frozen=True)
class GapCentroid:
    id: int
    centroid: list[float]
    size: int
    state: str = "open"


def nearest_gap(vector: list[float], gaps: list[GapCentroid], min_score: float) -> int | None:
    """Id of the gap with the highest cosine at or above `min_score`; ties go to the lowest id."""
    best_id: int | None = None
    best = min_score
    for gap in sorted(gaps, key=lambda g: g.id):
        score = cosine(vector, gap.centroid)
        if score >= min_score and (best_id is None or score > best):
            best_id, best = gap.id, score
    return best_id


def merged_centroid(centroid: list[float], size: int, vector: list[float]) -> list[float]:
    return [(c * size + v) / (size + 1) for c, v in zip(centroid, vector)]


def search_is_bad(feedback: str | None, judgement: str | None) -> bool:
    """The client's verdict, when there is one, wins over the judge's."""
    if feedback is not None:
        return feedback in ("useless", "partial")
    return judgement in ("unserved", "partial")


@dataclass(frozen=True)
class GapSummary:
    id: int
    origin: str
    state: str
    diagnosis: str | None
    label: str
    distinct_questions: int
    has_feedback: bool
    created_at: datetime
    book_attempts: int
    tune_attempts: int = 0
    # The search_config version the tune stage last rechecked the gap under
    # to a decision (closed or open); None: never.
    rechecked_config: int | None = None
    # A tune ran after the gap's last book attempt, so on the corpus that
    # book left (False: never tuned, or only before the last book).
    tuned_after_book: bool = False


MAX_TUNE_ATTEMPTS = 3


def waiting_for_tune(g: GapSummary, max_book_attempts: int) -> bool:
    """Books are exhausted for a missing gap: only a retuned search can still help."""
    return g.diagnosis == "missing" and g.book_attempts >= max_book_attempts


def stuck_after_tune(g: GapSummary, max_book_attempts: int) -> bool:
    """May the tune stage make the gap stuck (after a recheck)? A missing gap
    once its books are spent and a tune ran after the last of them; a
    misranked one after `MAX_TUNE_ATTEMPTS` tunes."""
    if g.diagnosis == "missing":
        return waiting_for_tune(g, max_book_attempts) and g.tuned_after_book
    return g.diagnosis == "misranked" and g.tune_attempts >= MAX_TUNE_ATTEMPTS


@dataclass(frozen=True)
class GapQuestion:
    """The newest search of one normalised question of a gap, with the newest
    feedback verdict among that question's searches."""

    record: SearchRecord
    feedback: str | None


def gap_priority(g: GapSummary) -> tuple:
    """Sort key: the user's gaps first, then the widest, then those a client
    complained about, then the oldest."""
    return (g.origin != "user", -g.distinct_questions, not g.has_feedback, g.created_at, g.id)


def closure_outcome(served: int, unserved: int, total: int) -> str | None:
    """`closed` on a majority served, `open` when a majority can no longer be
    reached, `None` while undecided."""
    if served * 2 > total:
        return "closed"
    if (total - unserved) * 2 <= total:
        return "open"
    return None


def wide_pool(original, fused, per_book, cap=24):
    """Passages outside the original top, fused rank first, then per-book rank
    (rank 1 of every book in book order, then rank 2, ...), no repeats."""
    seen = set(original)
    out = []

    def take(key):
        if key not in seen and len(out) < cap:
            seen.add(key)
            out.append(key)

    for key in fused:
        take(key)
    depth = max((len(ranking) for ranking in per_book), default=0)
    for rank in range(depth):
        for ranking in per_book:
            if rank < len(ranking):
                take(ranking[rank])
    return out
