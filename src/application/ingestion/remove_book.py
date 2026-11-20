"""Use case: remove a book from every store.

Reverse order of the write path, so nothing is ever left orphaned:
graph -> Qdrant -> Postgres. The graph is derived, so its failure is logged,
never raised.
"""
from __future__ import annotations

from dataclasses import dataclass

import logging

from domain.documents.ports import BookWriter, FragmentWriter
from domain.thoughts.ports import GraphWriter
from domain.vector_store.ports import BookVectorWriter, VectorWriter

log = logging.getLogger(__name__)


@dataclass
class RemoveBook:
    vectors: VectorWriter
    fragments: FragmentWriter
    books: BookWriter
    book_vectors: BookVectorWriter
    graph: GraphWriter | None = None

    def __call__(self, book_id: int) -> None:
        if self.graph is not None:
            try:
                self.graph.delete_for_book(book_id)
            except Exception as error:                                 # noqa: BLE001
                log.warning("graph cleanup for book %s failed: %s", book_id, error)
        self.vectors.delete_for_book(book_id)
        self.book_vectors.delete_book(book_id)
        self.fragments.delete_for_book(book_id)
        self.books.delete(book_id)
