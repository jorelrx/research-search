"""The knobs of a retrieval configuration, as plain data. Stdlib only."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

KNOWN_STRATEGIES = ("dense", "sparse", "lexical")
DEFAULT_STRATEGIES = ("dense", "lexical")
CONFIG_ORIGINS = ("env", "growth", "user")
MAX_WEIGHT = 10.0
# Why an accepted tune was stored inactive: another version was activated
# while it measured, and it was compared with the one that is gone.
ACTIVE_CHANGED = "active changed during the tune"


def superseded(measures: dict) -> dict:
    """An accepted tune's measures once the active version changed under it."""
    return {**measures, "accepted": False,
            "reasons": [*measures.get("reasons", []), ACTIVE_CHANGED]}


def parse_strategy_names(configured: str) -> list[str]:
    """Reads the configured list, refusing names it cannot build."""
    names: list[str] = []
    for raw in configured.split(","):
        name = raw.strip().lower()
        if not name or name in names:
            continue
        if name not in KNOWN_STRATEGIES:
            raise ValueError(
                f"unknown retrieval strategy {name!r} — known: {', '.join(KNOWN_STRATEGIES)}")
        names.append(name)
    return names or list(DEFAULT_STRATEGIES)


@dataclass(frozen=True)
class SearchParams:
    strategies: tuple[str, ...]
    weights: tuple[tuple[str, float], ...]
    rrf_k: int
    sparse_min_top_score: float
    rerank_candidates: int

    @classmethod
    def of(cls, strategies, weights: dict, rrf_k: int, sparse_min_top_score: float,
           rerank_candidates: int) -> "SearchParams":
        return cls(tuple(strategies),
                   tuple((name, round(float(weights[name]), 4)) for name in sorted(weights)),
                   rrf_k, sparse_min_top_score, rerank_candidates)

    def weight_map(self) -> dict[str, float]:
        return dict(self.weights)

    def to_dict(self) -> dict:
        return {"strategies": list(self.strategies), "weights": self.weight_map(),
                "rrf_k": self.rrf_k, "sparse_min_top_score": self.sparse_min_top_score,
                "rerank_candidates": self.rerank_candidates}

    @classmethod
    def from_dict(cls, d: dict) -> "SearchParams":
        return cls.of(d["strategies"], d["weights"], d["rrf_k"], d["sparse_min_top_score"],
                      d["rerank_candidates"])

    def key(self) -> tuple:
        """Identity of the ranking it produces: with one list, neither its
        weight nor k changes the order."""
        if len(self.strategies) == 1:
            return (self.strategies, self.sparse_min_top_score, self.rerank_candidates)
        weights = self.weight_map()
        return (self.strategies, tuple(weights.get(n, 1.0) for n in self.strategies),
                self.rrf_k, self.sparse_min_top_score, self.rerank_candidates)

    def validate(self, known: tuple[str, ...] = KNOWN_STRATEGIES) -> list[str]:
        errors: list[str] = []
        if not self.strategies:
            errors.append("strategies must name at least one strategy")
        seen: set[str] = set()
        for name in self.strategies:
            if name not in known:
                errors.append(f"unknown strategy {name!r} — known: {', '.join(known)}")
            elif name in seen:
                errors.append(f"strategy {name!r} is listed twice")
            seen.add(name)
        for name, weight in self.weights:
            if name not in known:
                errors.append(f"weight for unknown strategy {name!r} — known: {', '.join(known)}")
            elif not 0 <= weight <= MAX_WEIGHT:
                errors.append(f"weight of {name!r} must be between 0 and {MAX_WEIGHT:g}, "
                              f"got {weight}")
        if not 1 <= self.rrf_k <= 1000:
            errors.append(f"rrf_k must be between 1 and 1000, got {self.rrf_k}")
        if not 0 <= self.sparse_min_top_score <= 1:
            errors.append(
                f"sparse_min_top_score must be between 0 and 1, got {self.sparse_min_top_score}")
        if not 1 <= self.rerank_candidates <= 200:
            errors.append(
                f"rerank_candidates must be between 1 and 200, got {self.rerank_candidates}")
        return errors


@dataclass(frozen=True)
class SearchConfig:
    version: int
    params: SearchParams
    origin: str
    active: bool
    created_at: datetime | None = None
    measures: dict = field(default_factory=dict)
    activated_at: datetime | None = None
