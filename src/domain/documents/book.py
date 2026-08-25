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
    """Bibliographic metadata plus parsing diagnostics."""
    id: int
    work_key: str
    title: str
    subtitle: str = ""
    languages: list[str] = field(default_factory=list)
    publication_year: Optional[int] = None
    publisher: str = ""
    subjects: list[str] = field(default_factory=list)
    gutenberg_url: str = ""
    html_url: str = ""
    strategy: str = ""
    confidence: float = 0.0
    coverage: float = 0.0
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_structure(cls, structure: object) -> "Book":
        """Build Book from a BookStructure (domain.parsing)."""
        # Import here to avoid circular dependency
        from domain.parsing.book_structure import BookStructure
        from shared.utils.text import slug
        
        if not isinstance(structure, BookStructure):
            raise TypeError(f"Expected BookStructure, got {type(structure)}")
        
        # Generate work_key from title and first author
        author_slug = slug(structure.authors[0].name) if structure.authors else "anonymous"
        work_key = f"{slug(structure.title)}|{author_slug}"
        
        return cls(
            id=structure.id,
            work_key=work_key,
            title=structure.title,
            subtitle=structure.subtitle,
            languages=structure.languages,
            publication_year=structure.publication_year,
            publisher=structure.publisher,
            subjects=structure.subjects,
            gutenberg_url=structure.url_gutenberg,
            html_url=structure.url_html,
            strategy=structure.diagnostics.strategy,
            confidence=structure.diagnostics.confidence,
            coverage=structure.diagnostics.text_coverage,
            warnings=structure.diagnostics.warnings,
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
