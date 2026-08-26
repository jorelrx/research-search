"""Use case: remove a book from every store.

Reverse order of the write path, so nothing is ever left orphaned:
Qdrant -> Postgres.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.ports import BookWriter, FragmentWriter
from domain.vector_store.ports import BookVectorWriter, VectorWriter

@dataclass
class RemoveBook:
    vectors: VectorWriter
    fragments: FragmentWriter
    books: BookWriter
    book_vectors: BookVectorWriter

    def __call__(self, book_id: int) -> None:
        self.vectors.delete_for_book(book_id)
        self.book_vectors.delete_book(book_id)
        self.fragments.delete_for_book(book_id)
        self.books.delete(book_id)
