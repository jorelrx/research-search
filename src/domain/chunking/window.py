"""Window: retrieval slice of a fragment. Overlapping on purpose."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Window:
    """A retrieval slice of a fragment. Overlapping on purpose."""
    index: int
    text: str
