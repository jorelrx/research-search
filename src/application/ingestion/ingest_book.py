"""Use case: orchestrates the ingestion pipeline. Each stage records its
progress before the next one runs."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from application.chunking.chunk_book import ChunkBook
from application.documents.fetch_book import FetchBook
from application.graph.store_graph import StoreGraph
from application.knowledge.extract_entities import ExtractEntities
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.fragment import Fragment
from domain.documents.ports import BookWriter, FragmentWriter, IngestionStateWriter
from domain.ingestion import ingestion_stage as stage
from domain.parsing.book_structure import BookStructure
from shared.exceptions import InsufficientCoverage


class BookStructureWriter(Protocol):
    """Saves authors/translators and the division tree for a parsed book —
    see infrastructure.persistence.postgres.repositories.book_repository."""

    def save_structure(self, structure: BookStructure, fragments: list[Fragment]) -> None: ...


@dataclass
class IngestBook:
    fetch_book: FetchBook
    chunk_book: ChunkBook
    books: BookWriter
    structure_writer: BookStructureWriter
    fragments: FragmentWriter
    store_vectors: StoreVectors
    store_graph: StoreGraph
    extract_entities: ExtractEntities
    state: IngestionStateWriter
    min_coverage: float
    report: Callable[[str], None] = print

    def __call__(self, book_id: int, force: bool = False) -> dict:
        self.report(f"\n=== book {book_id} ===")
        self.report("1/6 fetching and parsing…")
        book, structure = self.fetch_book(book_id)

        coverage = structure.diagnostics.text_coverage
        self.report(f"    {structure.title} · coverage {coverage:.1%} · "
                     f"confidence {structure.diagnostics.confidence:.2f}")
        if coverage < self.min_coverage and not force:
            for warning in structure.diagnostics.warnings[:5]:
                self.report(f"    warning: {warning}")
            raise InsufficientCoverage(
                f"coverage {coverage:.1%} below {self.min_coverage:.0%}. "
                f"use force=True to ignore."
            )

        self.report("2/6 fragmenting…")
        fragments = self.chunk_book(structure)
        indexable = sum(1 for f in fragments if f.indexable)
        self.report(f"    {len(fragments)} fragments ({indexable} indexable)")

        self.report("3/6 writing text to Postgres…")
        self.books.save(book)
        self.structure_writer.save_structure(structure, fragments)
        saved = self.fragments.save_many(fragments)
        self.state.mark_stage(book_id, stage.TEXT, stage.OK)

        self.report("4/6 vectorising and writing to Qdrant…")
        try:
            sent = self.store_vectors(fragments)
            self.state.mark_stage(book_id, stage.VECTORS, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.VECTORS, stage.ERROR, str(error))
            raise

        self.report("5/6 writing structural graph to Neo4j…")
        try:
            self.store_graph(structure, fragments)
            self.state.mark_stage(book_id, stage.GRAPH, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.GRAPH, stage.ERROR, str(error))
            raise

        self.report("6/6 extracting knowledge (spaCy+GLiNER+GLiREL, no LLM)…")
        try:
            self.extract_entities(book_id)
            self.state.mark_stage(book_id, stage.KNOWLEDGE, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.KNOWLEDGE, stage.ERROR, str(error))
            raise

        self.state.mark_stage(book_id, stage.COMPLETED, stage.OK)
        self.report(f"    done: {saved} fragments · {sent} vectors\n")
        return {"book_id": book_id, "title": structure.title,
                "fragments": saved, "vectors": sent}
