"""Use case: orchestrates the ingestion pipeline. Each stage records its
progress before the next one runs."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol

from application.chunking.chunk_book import ChunkBook
from application.documents.fetch_book import FetchBook
from application.vector_store.store_book_vector import StoreBookVector
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.fragment import Fragment
from domain.documents.note import Note
from domain.documents.ports import (
    BookWriter, FragmentWriter, IngestionStateReader, IngestionStateWriter,
)
from domain.ingestion import ingestion_stage as stage
from domain.parsing.book_structure import BookStructure
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.contracts.unit_of_work import NullUnitOfWork, UnitOfWork
from shared.exceptions import InsufficientCoverage, JobCancelled

log = logging.getLogger(__name__)

# Kept short on purpose: a long label squeezes the bar's own columns, and the
# panel shows all seven at once. Stages 6 and 7 are derived data: their
# failure never undoes the book.
_STAGE_LABELS = (
    "1/7 fetch and parse",
    "2/7 fragment",
    "3/7 text to Postgres",
    "4/7 vectors to Qdrant",
    "5/7 book vector",
    "6/7 graph",
    "7/7 annotate",
)

class BookStructureWriter(Protocol):
    """Saves authors/translators and the division tree for a parsed book —
    see infrastructure.persistence.postgres.repositories.book_repository."""

    def save_structure(self, structure: BookStructure, fragments: list[Fragment]) -> None: ...

class NoteWriter(Protocol):
    """See infrastructure.persistence.postgres.repositories.note_repository."""

    def save_many(self, book_id: int, notes: list[Note]) -> None: ...

@dataclass
class IngestBook:
    fetch_book: FetchBook
    chunk_book: ChunkBook
    books: BookWriter
    structure_writer: BookStructureWriter
    fragments: FragmentWriter
    store_vectors: StoreVectors
    # Runs after stage 3 has written the book and its authors: it reads the
    # catalogue entry back out of Postgres rather than from the parse.
    store_book_vector: StoreBookVector
    state: IngestionStateWriter
    state_reader: IngestionStateReader
    chunker_version: str
    model_version: str
    min_coverage: float
    notes: NoteWriter | None = None
    # Owns the stage lifecycle. `store_vectors` shares this reporter but only
    # advances inside the stage opened for it here — the `n/7` numbering lives
    # in one place.
    progress: ProgressReporter = field(default_factory=NullProgress)
    # Spans the three writes of stage 3 (book, structure, fragments) so they
    # commit or roll back together — see shared.contracts.unit_of_work.
    unit_of_work: UnitOfWork = field(default_factory=NullUnitOfWork)
    # Stage 6: links the book's fragments to the rest of the acervo in the
    # derived graph. Wired with `own_stages=False` (this class owns the stage).
    link_echoes: Callable[[int], int] | None = None
    # Stage 7: concepts and claims by LLM. Like the graph it runs after the
    # book is `completed` and its failure never undoes it. Wired with
    # `own_stages=False`; a provider outage leaves the annotation pending.
    annotate_book: Callable[[int], dict] | None = None
    # The book's mind row (`book_mind`), as `(book_id, annotated_clean)`: the
    # text was (re)written, so the mind starts over. Called with False as
    # soon as the book is `completed` (a restart or a cancellation in stages
    # 6-7 must not leave the old phase over the new text), then with True
    # after stage 7 when it ran and left no fragment failed. A skipped book
    # never calls it; a failure inside it is logged, never fails the ingest.
    on_completed: Callable[[int, bool], None] | None = None

    def __call__(self, book_id: int, reingest: bool = False,
                 allow_low_coverage: bool = False, annotate: bool = True) -> dict:
        # Decided before anything is planned: a skipped book should not leave
        # seven pending stages drawn on the panel.
        decision = self._decide(book_id, reingest)
        if decision == "skip":
            self.progress.note(f"book {book_id} already ingested · skipped")
            return {"book_id": book_id, "title": "", "fragments": 0,
                    "vectors": 0, "skipped": True}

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
        if coverage < self.min_coverage and not allow_low_coverage:
            for warning in structure.diagnostics.warnings[:5]:
                self.progress.note(f"warning: {warning}")
            raise InsufficientCoverage(
                f"coverage {coverage:.1%} below {self.min_coverage:.0%}. "
                'Send {"allow_low_coverage": true} to ingest it anyway.'
            )

        self.progress.begin_stage(_STAGE_LABELS[1])
        try:
            fragments = self.chunk_book(structure)
            indexable = sum(1 for f in fragments if f.indexable)
            if not indexable:
                raise ValueError(f"book {book_id} has no indexable fragments")
            summary = f"{len(fragments)} fragments ({indexable} indexable)"
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(summary)

        self.progress.begin_stage(_STAGE_LABELS[2])
        try:
            with self.unit_of_work:
                self.books.save(book)
                self.structure_writer.save_structure(structure, fragments)
                saved = self.fragments.save_many(fragments)
                if self.notes is not None:
                    self.notes.save_many(
                        book_id, [Note.from_footnote(f) for f in structure.footnotes])
                # Replace the existing text and its resume marker atomically.
                # Never delete the book before its replacement is prepared.
                self.state.mark_stage(book_id, stage.TEXT, stage.OK)
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{saved} fragments")

        self.progress.begin_stage(_STAGE_LABELS[3])
        try:
            sent = (self.store_vectors(fragments, force=True)
                    if decision == "replace" else self.store_vectors(fragments))
            self.state.mark_stage(book_id, stage.VECTORS, stage.OK)
        except Exception as error:                                     # noqa: BLE001
            self.state.mark_stage(book_id, stage.VECTORS, stage.ERROR, str(error))
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{sent} vectors")

        self.progress.begin_stage(_STAGE_LABELS[4])
        try:
            self.store_book_vector(book_id)
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage()

        # Completed before the graph: the graph is derived, and a failure there
        # must leave a finished book (`POST /books/{id}/link` redoes it).
        self.state.mark_stage(book_id, stage.COMPLETED, stage.OK)
        # The text was (re)written: its mind starts over now, not after stage
        # 7 — a restart in stages 6-7 requeues an ingest that then skips.
        self._completed(book_id, False)

        result = {"book_id": book_id, "title": structure.title,
                  "fragments": saved, "vectors": sent, "skipped": False}
        self.progress.begin_stage(_STAGE_LABELS[5])
        summary = ""
        try:
            if self.link_echoes is None:
                self.progress.note("graph: not configured")
            else:
                result["echoes"] = self.link_echoes(book_id)
                summary = f"{result['echoes']} echoes"
        except JobCancelled:
            raise
        except Exception as error:                                     # noqa: BLE001
            self.progress.note(f"graph: failed: {error}")
            result["graph"] = f"failed: {error}"
        finally:
            self.progress.end_stage(summary)

        self.progress.begin_stage(_STAGE_LABELS[6])
        summary = ""
        try:
            if not annotate:
                # A growth ingest leaves annotation to the growth_mind job.
                self.progress.note("annotation: deferred to growth_mind")
                result["annotation"] = "deferred"
            elif self.annotate_book is None:
                self.progress.note("annotation: not configured")
            else:
                result["annotation"] = self.annotate_book(book_id)
                summary = (f"{result['annotation'].get('annotated', 0)} fragments"
                           f" annotated")
        except JobCancelled:
            raise
        except Exception as error:                                     # noqa: BLE001
            self.progress.note(f"annotation: failed: {error}")
            result["annotation"] = f"failed: {error}"
        finally:
            self.progress.end_stage(summary)
        annotation = result.get("annotation")
        if isinstance(annotation, dict) and not annotation.get("failed"):
            self._completed(book_id, True)

        self.progress.note(f"done: {saved} fragments · {sent} vectors")
        return result

    def _completed(self, book_id: int, annotated_clean: bool) -> None:
        if self.on_completed is None:
            return
        try:
            self.on_completed(book_id, annotated_clean)
        except Exception as error:                                     # noqa: BLE001
            log.warning("book %s: recording its mind failed: %s", book_id, error)
            self.progress.note(f"mind: not recorded: {error}")

    def _decide(self, book_id: int, reingest: bool) -> Literal["replace", "skip", "ingest"]:
        """One of 'replace', 'skip' or 'ingest'.

        'ingest' covers both a book that was never seen and one that stopped
        halfway: stage 4 works out for itself which windows are missing.
        """
        if reingest:
            return "replace"

        state = self.state_reader.state_of(book_id)
        if state is None:
            return "ingest"

        if not state.versions_match(self.chunker_version, self.model_version):
            self.progress.note(
                f"versions changed (chunker {state.chunker_version} -> "
                f"{self.chunker_version}, model {state.model_version} -> "
                f"{self.model_version}) · reingesting from scratch")
            return "replace"

        if state.completed_with(self.chunker_version, self.model_version):
            return "skip"
        return "ingest"
