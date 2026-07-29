"""Use case: remove a book from every store.

Reverse order of the write path, so nothing is ever left orphaned:
Neo4j -> Qdrant -> Postgres.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.ports import BookWriter, FragmentWriter
from domain.graph.ports import GraphWriter
from domain.vector_store.ports import VectorWriter


@dataclass
class RemoveBook:
    graph: GraphWriter
    vectors: VectorWriter
    fragments: FragmentWriter
    books: BookWriter

    def __call__(self, book_id: int) -> None:
        self.graph.delete_for_book(book_id)
        self.vectors.delete_for_book(book_id)
        self.fragments.delete_for_book(book_id)
        self.books.delete(book_id)
