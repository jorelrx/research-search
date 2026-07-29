"""Use case: store a book's structural graph."""
from __future__ import annotations

from dataclasses import dataclass

from domain.chunking.fragment import Fragment
from domain.graph.ports import GraphWriter
from domain.parsing.book_structure import BookStructure


@dataclass
class StoreGraph:
    graph_writer: GraphWriter

    def __call__(self, book: BookStructure, fragments: list[Fragment]) -> None:
        self.graph_writer.store_structure(book, fragments)
