"""Reading the two question backlogs."""
from __future__ import annotations

import json
from collections.abc import Iterable

from domain.growth.gaps import normalise_question


def unanswered_questions(lines: Iterable[str]) -> list[str]:
    return [s for s in (line.strip() for line in lines) if s]


def bad_answer_queries(lines: Iterable[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        query = data.get("query") if isinstance(data, dict) else None
        if isinstance(query, str) and query.strip():
            out.append(query.strip())
    return out


def dedupe(questions: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for q in questions:
        key = normalise_question(q)
        if key not in seen:
            seen.add(key)
            out.append(q)
    return out
