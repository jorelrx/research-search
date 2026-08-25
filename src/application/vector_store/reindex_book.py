"""Use case: rebuild a book's vectors from the text already in Postgres.

The index died twice while the text stayed intact (see
`shared.exceptions.ZeroDenseVector`). Both repairs meant re-encoding, not
re-fetching: Postgres is the source of truth, so a rebuild has no reason to
touch the network, the parser, or the coverage gate. This is that path, made
into a command instead of a hand-run script.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.documents.ports import FragmentReader
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import SourceNotFound
from .store_book_vector import StoreBookVector
from .store_vectors import StoreVectors

_STAGE_LABELS = (
    "1/3 fragments from Postgres",
    "2/3 vectors to Qdrant",
    "3/3 book vector",
)


@dataclass
class ReindexBook:
    fragments: FragmentReader
    # Wired WITHOUT an inventory on purpose: with one, StoreVectors reuses the
    # windows already in Qdrant, which is precisely what a rebuild distrusts.
    # Without one it wipes the book first, so no orphan survives the rewrite.
    store_vectors: StoreVectors
    # A rebuild distrusts what Qdrant holds, and the catalogue vector is in
    # Qdrant too — so it is rewritten unconditionally, exactly like the
    # fragment windows.
    store_book_vector: StoreBookVector
    # This use case knows the stage names and their numbering, so it opens and
    # closes them; StoreVectors only counts fragments inside stage 2.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int) -> int:
        """Returns the number of points written."""
        self.progress.plan(list(_STAGE_LABELS))
        self.progress.note(f"book {book_id}")

        self.progress.begin_stage(_STAGE_LABELS[0])
        try:
            fragments = self.fragments.for_book(book_id)
        finally:
            self.progress.end_stage()

        if not fragments:
            # Silently writing nothing would report a successful rebuild of a
            # book that is not there.
            raise SourceNotFound(
                f"book {book_id} has no fragment in Postgres — nothing to "
                "reindex. Ingest it first:  acervo ingest "
                f"{book_id}")

        indexable = sum(1 for fragment in fragments if fragment.indexable)
        self.progress.note(f"{len(fragments)} fragments · {indexable} indexable")

        self.progress.begin_stage(_STAGE_LABELS[1])
        try:
            written = self.store_vectors(fragments)
        finally:
            self.progress.end_stage()

        self.progress.begin_stage(_STAGE_LABELS[2])
        try:
            self.store_book_vector(book_id)
        finally:
            self.progress.end_stage()

        self.progress.note(f"done: {written} vectors")
        return written
