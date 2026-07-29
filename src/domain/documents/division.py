"""Division: a node from the book's structure tree. Pure data, no I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Division:
    """A single node of the recursive structure tree."""
    path: str
    type: str = "division"
    role: str = "content"
    title: str = ""
    label: str = ""
    detected_number: Optional[int] = None
    anchor: str = ""
    source_tag: str = ""
    classes: list[str] = field(default_factory=list)
    synthetic: bool = False
    confirmed_by_toc: bool = False
    origin: str = ""
    confidence: float = 0.0
    depth: int = 0
    word_count: int = 0
    paragraph_count: int = 0
