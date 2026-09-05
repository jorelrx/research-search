"""Book: the bibliographic entity. Pure data, no I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Author:
    slug: str
    name: str
    birth_year: Optional[int] = None
    death_year: Optional[int] = None


@dataclass
class Book:
    """The bibliographic row.

    Collections — subjects, languages, shelves, formats, summaries — are tables
    of their own and come by join, the way authors always did. Parser
    provenance is not persisted at all (spec §5).
    """
    id: int
    work_key: str
    title: str
    subtitle: str = ""
    raw_title: str = ""
    publication_year: Optional[int] = None
    publisher: str = ""
    publication_place: str = ""
    original_publication: str = ""
    release_date: str = ""
    credits: str = ""
    rights: str = ""
    copyright: Optional[bool] = None
    media_type: str = ""
    download_count: Optional[int] = None
    gutenberg_url: str = ""
    html_url: str = ""

    @classmethod
    def from_structure(cls, structure: object) -> "Book":
        """Build Book from a BookStructure (domain.parsing)."""
        from domain.parsing.book_structure import BookStructure
        from shared.utils.text import slug

        if not isinstance(structure, BookStructure):
            raise TypeError(f"Expected BookStructure, got {type(structure)}")

        author_slug = slug(structure.authors[0].name) if structure.authors else "anonymous"
        work_key = f"{slug(structure.title)}|{author_slug}"

        return cls(
            id=structure.id,
            work_key=work_key,
            title=structure.title,
            subtitle=structure.subtitle,
            raw_title=structure.raw_title,
            publication_year=structure.publication_year,
            publisher=structure.publisher,
            publication_place=structure.publication_place,
            original_publication=structure.original_publication,
            release_date=structure.gutenberg_release_date,
            credits=structure.credits,
            rights=structure.rights,
            copyright=structure.copyright,
            media_type=structure.media_type,
            download_count=structure.downloads,
            gutenberg_url=structure.url_gutenberg,
            html_url=structure.url_html,
        )


@dataclass
class BookMetadata:
    """The catalogue entry, flattened for embedding.

    Separate from `Book` because `Book` carries parser diagnostics (strategy,
    coverage, warnings) that have nothing to do with what a reader searches
    for, and because authors live in another table — `Book` never held them.
    """
    id: int
    title: str
    subtitle: str
    authors: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
