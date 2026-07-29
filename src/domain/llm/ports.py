"""What the outside world must provide for LLM-backed enrichment."""
from __future__ import annotations

from typing import Protocol


class CompletionModel(Protocol):
    """Structured completion: prompt in, JSON-Schema-shaped dict out."""

    def complete_structured(self, system: str, message: str, schema: dict) -> dict: ...


class EmptyResponse(RuntimeError):
    """The model returned no JSON — almost always the token ceiling was hit."""
