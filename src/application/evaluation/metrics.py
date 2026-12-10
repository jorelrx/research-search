"""Scoring a run, and finding where a bigger configuration lost a hit."""
from __future__ import annotations


def metrics(ranks: dict) -> dict:
    total = len(ranks)
    found = [r for r in ranks.values() if r]
    return {
        "top1": sum(1 for r in found if r == 1) / total,
        "top3": sum(1 for r in found if r <= 3) / total,
        "recall": len(found) / total,
        "mrr": sum(1 / r for r in found) / total,
    }


def lost(results: dict, smaller: str, bigger: str) -> list[tuple[str, int | None]]:
    return [(q, results[bigger][q]) for q in results[bigger]
            if results[smaller][q] == 1 and results[bigger][q] != 1]


def degradation_pairs(configs: list[dict]) -> list[tuple[str, str]]:
    """Every (smaller, bigger) pair whose top-1 hits the bigger one must keep.

    Two ways one configuration can contain another: it fans out a superset of
    the strategies, or it adds a stage/guard on top of the same ones. The
    second is declared, because no naming convention can infer it.
    """
    by_name = {c["name"]: c for c in configs}
    pairs: list[tuple[str, str]] = []
    for name, config in by_name.items():
        others = {n: set(c["strategies"]) for n, c in by_name.items()}
        for other in others:
            if other != name and others[other] < others[name]:
                pairs.append((other, name))
        if config.get("adds_to"):
            pairs.append((config["adds_to"], name))
        if config.get("weaker_than"):
            pairs.append((name, config["weaker_than"]))
    return pairs


def degradation(results: dict, configs: list[dict]
                ) -> list[tuple[str, str, str, int | None]]:
    """Every top-1 hit a SMALLER configuration had and a bigger one lost."""
    return [(s, b, q, now) for s, b in degradation_pairs(configs)
            for q, now in lost(results, s, b)]
