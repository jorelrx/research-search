"""Use case: remove a book's structural graph."""
from __future__ import annotations

from dataclasses import dataclass

from domain.graph.ports import GraphWriter


@dataclass
class RemoveGraph:
    graph_writer: GraphWriter

    def __call__(self, book_id: int) -> None:
        self.graph_writer.delete_for_book(book_id)
