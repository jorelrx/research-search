"""Assertion: one vote — a mention or a relation — from an extractor or the LLM.

`predicate` values (for `type="relation"`) are prompted to GLiREL as zero-shot
relation labels, same caveat as `entity.ENTITY_TYPES` — kept in Portuguese as
DATA until verified against a real extraction run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

RELATION_VERBS = ["DEFINE", "CRITICA", "CITA", "INFLUENCIA", "OPOE", "EXEMPLIFICA"]


@dataclass
class Assertion:
    type: str  # "mention" | "relation"
    subject: str
    predicate: str | None
    object: str | None
    source_path: str
    confidence: float
    weight: float
    content: dict[str, Any] = field(default_factory=dict)
