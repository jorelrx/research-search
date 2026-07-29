"""`_Node`: the mutable intermediate tree the segmentation cascade builds.

Not part of the domain contract (`Division` is immutable-shaped and already
positioned). `_Node` is purely an infrastructure builder object — it exists
only between "which tag opens a division" (strategies.py) and "collapse into
the recursive `Division` tree" (normalise.py). Port of `gutendex_pro/modelos.py::_No`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

from domain.parsing.book_structure import Illustration
from domain.parsing.paragraph import Paragraph


@dataclass
class _Node:
    rank: int
    tag: str
    raw_title: str
    anchor: str
    classes: List[str]
    synthetic: bool
    epub_type: str = ""
    toc_title: str = ""            # title coming from the TOC, when present
    forced_role: str = ""          # imposed role (e.g. "title_page" for the title page)
    blocks: List[Paragraph] = field(default_factory=list)
    illustrations: List[Illustration] = field(default_factory=list)
    children: List["_Node"] = field(default_factory=list)
