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
    type: str = "paragraph"                     # always overwritten; real values:
                                                 # text | quote | verse | pre | list | table
                                                 # (note-typed ones are extracted into footnotes[])
    lines: list[str] = field(default_factory=list)        # verse/pre
    items: list[str] = field(default_factory=list)        # list
    cells: list[list[str]] = field(default_factory=list)  # table
    marks: list[Mark] = field(default_factory=list)
    page: str | None = None
    anchor: str = ""
    word_count: int = 0                         # feeds Statistics.word_count (summed);
                                                 # also drives the `word_count <= 5` short-
                                                 # paragraph segmentation heuristic
    character_count: int = 0                    # feeds Statistics.character_count (summed)


@dataclass
class Footnote:
    id: str
    label: str
    text: str
    references: list[str] = field(default_factory=list)   # paths of the calling paragraphs
    path: str = ""                              # source location of the footnote itself
    anchor: str = ""                            # source anchor of the footnote itself
                                                 # (distinct from `references`, which lists
                                                 # who cites it — this is where it lives, so
                                                 # it can be reinserted at its call sites)
