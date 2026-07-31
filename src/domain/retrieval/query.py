"""A question, turned into queryable representations. No LLM, all deterministic."""
from __future__ import annotations

from dataclasses import dataclass, field

from shared.types import DenseVector, SparseVector


@dataclass
class Query:
    text: str
    dense: DenseVector = field(default_factory=list)
    sparse: SparseVector = field(default_factory=dict)
