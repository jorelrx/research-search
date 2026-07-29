"""Footnote: a note referenced from the text. Pure data, no I/O."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Note:
    """A footnote with its body text and back-references."""
    id: str
    label: str
    text: str
    references: list[str] = field(default_factory=list)  # paths of calling paragraphs
