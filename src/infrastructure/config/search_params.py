"""The search settings a replay runs under, read off the process settings."""
from __future__ import annotations

from application.evaluation.replay import ReplayDefaults


def replay_defaults(s) -> ReplayDefaults:
    """The eight search settings a replay runs under, read off `settings()`."""
    return ReplayDefaults(
        weights=s.weights, rrf_k=s.rrf_k, strategy_limit=s.strategy_limit,
        strategy_timeout=s.strategy_timeout, default_top=s.default_top,
        rerank_candidates=s.rerank_candidates,
        rerank_min_top_score=s.rerank_min_top_score,
        sparse_min_top_score=s.sparse_min_top_score)
