"""What the outside world must provide for parsing to happen."""
from __future__ import annotations

from typing import Any, Protocol

from .book_structure import BookStructure


class DocumentParser(Protocol):
    """Turns a Gutenberg HTML document into the standard structure."""

    def parse(self, html: str, metadata: dict[str, Any]) -> BookStructure: ...


class BookSource(Protocol):
    """Fetches raw HTML and bibliographic metadata for a book."""

    def fetch_html(self, book_id: int) -> str: ...

    def fetch_metadata(self, book_id: int) -> dict[str, Any]: ...
