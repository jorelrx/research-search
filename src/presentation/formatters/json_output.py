"""--json output: stable contract for API, front-end, and answer generation (phase 2)."""
from __future__ import annotations

import json
from dataclasses import asdict

from domain.retrieval.passage import Passage


def as_json(question: str, passages: list[Passage], candidates: int,
            milliseconds: int, warnings: list[str] | None = None) -> str:
    return json.dumps({
        "question": question,
        "candidates": candidates,
        "milliseconds": milliseconds,
        "warnings": warnings or [],
        "passages": [
            {
                "score": p.score,
                "strategies": p.strategies,
                "scores_by_strategy": p.scores_by_strategy,
                "rerank_score": p.rerank_score,
                "book_title": p.book_title,
                "authors": p.author_names,
                "url": p.url,
                "fragment": asdict(p.fragment),
                "notes": p.notes,
                "neighbours": [asdict(n) for n in p.neighbours],
            }
            for p in passages
        ],
    }, ensure_ascii=False, indent=2)
