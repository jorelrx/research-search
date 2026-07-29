"""The output contract: a book collapsed into one recursive `Division` tree.

Translated field-by-field from `gutendex_pro.modelos_v5.Divisao`/`LivroV5` (the V5
contract — see project CLAUDE.md, "Two output contracts"). V4's fixed
Capítulo/Subcapítulo/Seção tree is not ported: Task 2's plan discontinues V4 and
keeps only the recursive `Division` shape.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .diagnostics import Diagnostics, Statistics
from .paragraph import Footnote, Paragraph


@dataclass
class Author:
    name: str
    normalized_name: str = ""
    birth_year: Optional[int] = None
    death_year: Optional[int] = None


@dataclass
class Illustration:
    src: str
    alt: str = ""


@dataclass
class TocEntry:
    """One row of the book's own, published table of contents."""
    title: str
    anchor: str = ""
    level: int = 1
    found_in_text: bool = False


@dataclass
class Division:
    """A single node of the recursive structure tree.

    `role` (`content|preface|introduction|appendix|notes|…`) plus position decide
    front/body/back-matter placement. `type` (`chapter|part|book|poem|letter|…`) is
    inferred from the label, when reliable, and is informational only — depth comes
    strictly from the node's position in the tree, never from `type` or `label`.
    """
    path: str = ""
    type: str = "division"              # volume|part|book|chapter|section|poem|letter|…
    role: str = "content"                # content|title_page|preface|appendix|notes|…
    title: str = ""
    label: str = ""                     # "CHAPTER I", when detected
    detected_number: Optional[int] = None
    anchor: str = ""
    source_tag: str = ""
    classes: list[str] = field(default_factory=list)
    synthetic: bool = False
    confirmed_by_toc: bool = False
    origin: str = ""                     # heading|toc|container|pseudo|separator|synthetic
    confidence: float = 0.0              # confidence specific to this division
    depth: int = 0                       # 0 = top (informational only; the tree is free-form)
    paragraphs: list[Paragraph] = field(default_factory=list)
    illustrations: list[Illustration] = field(default_factory=list)
    divisions: list["Division"] = field(default_factory=list)


@dataclass
class BookStructure:
    """The standardized, JSON-serializable hierarchy every book normalizes to."""
    id: int
    title: str
    subtitle: str = ""
    authors: list[Author] = field(default_factory=list)
    translators: list[Author] = field(default_factory=list)
    publisher: str = ""
    publication_place: str = ""
    publication_year: Optional[int] = None
    original_publication: str = ""
    gutenberg_release_date: str = ""
    credits: str = ""
    rights: str = ""
    languages: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    shelves: list[str] = field(default_factory=list)
    downloads: int = 0
    formats: dict[str, str] = field(default_factory=dict)
    url_html: str = ""
    url_gutenberg: str = ""
    schema_version: str = "5.0"
    original_toc: list[TocEntry] = field(default_factory=list)
    divisions: list[Division] = field(default_factory=list)   # single tree, book order
    footnotes: list[Footnote] = field(default_factory=list)
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    statistics: Statistics = field(default_factory=Statistics)
