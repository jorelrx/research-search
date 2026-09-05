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
    anchor: str = ""

    @classmethod
    def from_footnote(cls, footnote: object) -> "Note":
        """Build a Note from a domain.parsing.paragraph.Footnote.

        Typed as `object` rather than importing Footnote: `documents` and
        `parsing` are sibling packages, and `Book.from_structure` already takes
        the same approach for the same reason.
        """
        return cls(id=footnote.id, label=footnote.label, text=footnote.text,
                   references=list(footnote.references), anchor=footnote.anchor)
