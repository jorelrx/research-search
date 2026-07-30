"""Use case: orchestrates the ingestion pipeline. Each stage records its
progress before the next one runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from application.chunking.chunk_book import ChunkBook
from application.documents.fetch_book import FetchBook
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.fragment import Fragment
from domain.documents.ports import BookWriter, FragmentWriter, IngestionStateWriter
from domain.ingestion import ingestion_stage as stage
from domain.parsing.book_structure import BookStructure
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import InsufficientCoverage


# Kept short on purpose: a long label squeezes the bar's own columns, and the
# panel shows all four at once.
_STAGE_LABELS = (
    "1/4 fetch and parse",
    "2/4 fragment",
    "3/4 text to Postgres",
    "4/4 vectors to Qdrant",
)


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
    state: IngestionStateWriter
    min_coverage: float
    # Owns the stage lifecycle. `store_vectors` shares this reporter but only
    # advances inside the stage opened for it here — the `n/4` numbering lives
    # in one place.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int, force: bool = False) -> dict:
        # Announced upfront so the renderer can show what is still coming.
        self.progress.plan(list(_STAGE_LABELS))
        self.progress.note(f"book {book_id}")

        # Every stage closes on the way out, including under an exception: a
        # stage left open keeps the renderer spinning on it forever.
        self.progress.begin_stage(_STAGE_LABELS[0])
        try:
            book, structure = self.fetch_book(book_id)
            coverage = structure.diagnostics.text_coverage
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"coverage {coverage:.1%}")

        self.progress.note(f"{structure.title} · strategy "
                            f"{structure.diagnostics.strategy} · "
                            f"confidence {structure.diagnostics.confidence:.2f}")
        if coverage < self.min_coverage and not force:
            for warning in structure.diagnostics.warnings[:5]:
                self.progress.note(f"warning: {warning}")
            raise InsufficientCoverage(
                f"coverage {coverage:.1%} below {self.min_coverage:.0%}. "
                f"use force=True to ignore."
            )

        self.progress.begin_stage(_STAGE_LABELS[1])
        try:
            fragments = self.chunk_book(structure)
            indexable = sum(1 for f in fragments if f.indexable)
            summary = f"{len(fragments)} fragments ({indexable} indexable)"
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(summary)

        self.progress.begin_stage(_STAGE_LABELS[2])
        try:
            self.books.save(book)
            self.structure_writer.save_structure(structure, fragments)
            saved = self.fragments.save_many(fragments)
            self.state.mark_stage(book_id, stage.TEXT, stage.OK)
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{saved} fragments")

        self.progress.begin_stage(_STAGE_LABELS[3])
        try:
            sent = self.store_vectors(fragments)
            self.state.mark_stage(book_id, stage.VECTORS, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.VECTORS, stage.ERROR, str(error))
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{sent} vectors")

        self.state.mark_stage(book_id, stage.COMPLETED, stage.OK)
        self.progress.note(f"done: {saved} fragments · {sent} vectors")
        return {"book_id": book_id, "title": structure.title,
                "fragments": saved, "vectors": sent}
