"""The paragraph payload: plain text plus every structure the HTML carried."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Mark:
    """An in-text event that plain text would silently drop.

    type: "note" | "page" | "sidenote"
    """
    word_offset: int
    type: str
    value: str


@dataclass
class Paragraph:
    number: int
    path: str
    text: str                                   # plain, always present, search-ready
    type: str = "paragraph"                     # paragraph | verse | pre | list | table
    lines: list[str] = field(default_factory=list)        # verse/pre
    items: list[str] = field(default_factory=list)        # list
    cells: list[list[str]] = field(default_factory=list)  # table
    marks: list[Mark] = field(default_factory=list)
    page: str | None = None
    anchor: str = ""


@dataclass
class Footnote:
    id: str
    label: str
    text: str
    references: list[str] = field(default_factory=list)   # paths of the calling paragraphs
