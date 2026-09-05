"""Read and write are different types on purpose."""
from __future__ import annotations

from typing import Protocol

from domain.chunking.fragment import Fragment
from domain.ingestion.ingestion_state import IngestionState

from .book import Book, BookMetadata
from .note import Note


class BookWriter(Protocol):
    def save(self, book: Book) -> None: ...

    def delete(self, book_id: int) -> None: ...


class BookReader(Protocol):
    def get(self, book_id: int) -> Book | None: ...

    def list_all(self) -> list[Book]: ...


class FragmentWriter(Protocol):
    def save_many(self, fragments: list[Fragment]) -> int: ...

    def delete_for_book(self, book_id: int) -> None: ...


class FragmentReader(Protocol):
    def get_many(self, keys: list[str]) -> list[Fragment]: ...

    def for_book(self, book_id: int) -> list[Fragment]: ...

    def neighbours(self, book_id: int, global_order: int, radius: int) -> list[Fragment]: ...


class NoteReader(Protocol):
    def get_many(self, book_id: int) -> list[Note]: ...


class IngestionStateWriter(Protocol):
    def mark_stage(self, book_id: int, stage: str, status: str,
                   error: str | None = None) -> None: ...


class IngestionStateReader(Protocol):
    def state_of(self, book_id: int) -> IngestionState | None: ...


class BookMetadataReader(Protocol):
    """Reads the catalogue entry a book vector is built from.

    A separate port from `BookWriter` because the three callers that need it —
    ingestion, reindex and backfill — only read, and because reading it from
    Postgres rather than from the parse means a rebuild never touches the
    network.
    """

    def metadata_for(self, book_id: int) -> "BookMetadata | None": ...

    def all_ids(self) -> list[int]: ...


class VocabularyReader(Protocol):
    """The controlled vocabularies Postgres owns.

    Read once at composition time, not per call: the values change only when
    `schema.sql` changes, and the process is restarted for that anyway.
    """

    def editorial_roles(self) -> frozenset[str]: ...

    def fts_configs(self) -> dict[str, str]: ...
