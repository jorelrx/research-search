"""Pure arithmetic over questions and gap centroids."""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass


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
