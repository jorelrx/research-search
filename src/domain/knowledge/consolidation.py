"""assertion[] -> consolidated weight. Pure math, no I/O.

Noisy-OR: final_weight = 1 - Π(1 - weight_i), where weight_i = model tier ×
declared confidence. Agreement accumulates: two weak models agreeing surpass
one strong model alone.

**The product runs over DISTINCT MODELS, never over `Assertion` rows.** A row
is not independent evidence: the same model fires one row per sentence where
the entity appears, and every reingestion/re-enrichment opens a new pass that
reprocesses the whole book. Multiplying row by row saturates the weight near
1.0 for any minimally frequent entity and turns "the same deterministic model
ran 5 times" into "5 sources agree". That is why rows are aggregated first
WITHIN each `(provider, model)` — `max(tier × confidence)`, that model's
strongest vote — and only then is noisy-OR applied ACROSS distinct models.
`agreement` counts distinct `(provider, model)` pairs, consistent with
`models` (which lists exactly those pairs).
"""
from __future__ import annotations

from typing import Iterable


def weights_by_model(rows: list[dict]) -> dict[str, float]:
    """`{"provider:model": max(tier * confidence)}` — one vote per model.

    Collapses the N rows the same model generated (several sentences, several
    passes) into its strongest vote, so noisy-OR only combines genuinely
    independent sources.
    """
    weights: dict[str, float] = {}
    for row in rows:
        key = f"{row['provider']}:{row['model']}"
        weight = row["tier"] * row["confidence"]
        if weight > weights.get(key, 0.0):
            weights[key] = weight
    return weights


def noisy_or(weights: Iterable[float]) -> float:
    complement = 1.0
    for weight in weights:
        complement *= (1 - weight)
    return 1 - complement
