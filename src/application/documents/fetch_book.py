"""Use case: fetch and parse a book by ID."""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.documents.book import Book
from domain.parsing.book_structure import BookStructure
from domain.parsing.ports import BookSource, DocumentParser
from shared.contracts.progress import NullProgress, ProgressReporter


@dataclass
class FetchBook:
    source: BookSource
    parser: DocumentParser
    # Reports inside the stage its caller opened — never opens one itself.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int) -> tuple[Book, BookStructure]:
        """Fetch HTML, parse it, and return both the entity and full structure."""
        self.progress.detail(f"downloading the HTML of book {book_id}")
        html = self.source.fetch_html(book_id)

        self.progress.detail("fetching Gutendex metadata")
        metadata = self.source.fetch_metadata(book_id)

        # The heaviest part of this stage on a long book: boilerplate removal,
        # TOC extraction and the whole strategy cascade happen in here.
        self.progress.detail(f"parsing {len(html):,} characters of HTML")
        structure = self.parser.parse(html, metadata)

        book = Book.from_structure(structure)
        return book, structure
