"""Use case: reference -> parsed structure. Knows no HTML."""
from __future__ import annotations

from dataclasses import dataclass

from domain.parsing.book_structure import BookStructure
from domain.parsing.ports import BookSource, DocumentParser


@dataclass
class ParseDocument:
    source: BookSource
    parser: DocumentParser

    def __call__(self, book_id: int) -> BookStructure:
        html = self.source.fetch_html(book_id)
        metadata = self.source.fetch_metadata(book_id)
        return self.parser.parse(html, metadata)
