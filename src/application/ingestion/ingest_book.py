"""Use case: orchestrates the ingestion pipeline. Each stage records its
progress before the next one runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from application.chunking.chunk_book import ChunkBook
from application.documents.fetch_book import FetchBook
from application.graph.store_graph import StoreGraph
from application.knowledge.extract_entities import ExtractEntities
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.fragment import Fragment
from domain.documents.ports import BookWriter, FragmentWriter, IngestionStateWriter
from domain.ingestion import ingestion_stage as stage
from domain.ingestion.ports import ProgressReporter
from domain.ingestion.progress import NullProgress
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
    # Owns the stage lifecycle. `store_vectors` and `extract_entities` share
    # this reporter but only advance inside the stage opened for them here —
    # the `n/6` numbering lives in one place.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int, force: bool = False) -> dict:
        self.progress.note(f"book {book_id}")

        # Every stage closes in a `finally`: a stage left open on the way out
        # would keep the renderer's live region running under the traceback.
        self.progress.begin_stage("1/6 fetch and parse")
        try:
            book, structure = self.fetch_book(book_id)
            coverage = structure.diagnostics.text_coverage
        finally:
            self.progress.end_stage()

        self.progress.note(f"{structure.title} · coverage {coverage:.1%} · "
                            f"confidence {structure.diagnostics.confidence:.2f}")
        if coverage < self.min_coverage and not force:
            for warning in structure.diagnostics.warnings[:5]:
                self.progress.note(f"warning: {warning}")
            raise InsufficientCoverage(
                f"coverage {coverage:.1%} below {self.min_coverage:.0%}. "
                f"use force=True to ignore."
            )

        self.progress.begin_stage("2/6 fragment")
        try:
            fragments = self.chunk_book(structure)
            indexable = sum(1 for f in fragments if f.indexable)
            summary = f"{len(fragments)} fragments ({indexable} indexable)"
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(summary)

        self.progress.begin_stage("3/6 text to Postgres")
        try:
            self.books.save(book)
            self.structure_writer.save_structure(structure, fragments)
            saved = self.fragments.save_many(fragments)
            self.state.mark_stage(book_id, stage.TEXT, stage.OK)
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{saved} fragments")

        self.progress.begin_stage("4/6 vectors to Qdrant")
        try:
            sent = self.store_vectors(fragments)
            self.state.mark_stage(book_id, stage.VECTORS, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.VECTORS, stage.ERROR, str(error))
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{sent} vectors")

        self.progress.begin_stage("5/6 graph to Neo4j")
        try:
            self.store_graph(structure, fragments)
            self.state.mark_stage(book_id, stage.GRAPH, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.GRAPH, stage.ERROR, str(error))
            self.progress.end_stage()
            raise
        self.progress.end_stage()

        # Kept short on purpose: a long label squeezes the bar's own columns.
        self.progress.begin_stage("6/6 knowledge")
        try:
            knowledge = self.extract_entities(book_id)
            self.state.mark_stage(book_id, stage.KNOWLEDGE, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.KNOWLEDGE, stage.ERROR, str(error))
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{knowledge['ok']} ok · {knowledge['error']} error")

        self.state.mark_stage(book_id, stage.COMPLETED, stage.OK)
        self.progress.note(f"done: {saved} fragments · {sent} vectors")
        return {"book_id": book_id, "title": structure.title,
                "fragments": saved, "vectors": sent}
