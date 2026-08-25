"""The `books` collection mirrors `fragments`: dense + sparse, IDF modifier.

`divisions` must be gone. It was created by every provision since the refactor
and never written to once — a collection nothing reads is a collection nobody
notices going wrong.
"""
from __future__ import annotations

import inspect

from domain.vector_store.ports import BookVectorWriter
from infrastructure.persistence.qdrant import collections
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)


def test_divisions_collection_is_not_created_any_more() -> None:
    source = inspect.getsource(collections.create_collections)
    assert "divisions" not in source


def test_books_collection_is_created() -> None:
    source = inspect.getsource(collections.create_collections)
    assert "books_collection" in source


def test_repository_satisfies_the_writer_port() -> None:
    for name in ("upsert_book", "delete_book", "stored_ids"):
        assert hasattr(BookVectorRepository, name), name
        declared = inspect.signature(getattr(BookVectorWriter, name))
        actual = inspect.signature(getattr(BookVectorRepository, name))
        assert list(declared.parameters) == list(actual.parameters), name
