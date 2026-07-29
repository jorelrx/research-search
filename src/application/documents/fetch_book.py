"""Use case: fetch and parse a book by ID."""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.book import Book
from domain.parsing.book_structure import BookStructure
from domain.parsing.ports import BookSource, DocumentParser


@dataclass
class FetchBook:
    source: BookSource
    parser: DocumentParser

    def __call__(self, book_id: int) -> tuple[Book, BookStructure]:
        """Fetch HTML, parse it, and return both the entity and full structure."""
        html = self.source.fetch_html(book_id)
        metadata = self.source.fetch_metadata(book_id)
        structure = self.parser.parse(html, metadata)
        book = Book.from_structure(structure)
        return book, structure
