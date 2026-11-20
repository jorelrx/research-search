"""Use case: rebuild one book's place in the derived graph.

Runs as stage 6 of the ingest, and again on its own (`POST /books/{id}/link`,
`POST /admin/graph/rebuild`). A book's echoes depend on every other book, and
Qdrant's kNN is asymmetric, so a pair may be found from only one side. This
use case writes only *this book's side* of each edge: the graph keeps both
sides' scores per edge (`GraphWriter.replace_echoes`), so it is the union of
what every linked book found and does not depend on the order books were
linked in. Computed once at ingest, the first books of the acervo still miss
the pairs only they would find against later arrivals until they are relinked;
the rebuild wipes the version's subgraph and relinks every book, so its result
depends only on what Postgres and Qdrant hold.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.documents.ports import BookReader, FragmentReader
from domain.thoughts.echo import Echo, aggregate
from domain.thoughts.ports import EchoSource, GraphWriter
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import SourceNotFound

_STAGE_LABELS = (
    "1/3 fragments from Postgres",
    "2/3 echoes from Qdrant",
    "3/3 graph write",
)


@dataclass
class LinkEchoes:
    fragments: FragmentReader
    books: BookReader
    source: EchoSource
    graph: GraphWriter
    k: int
    min_score: float
    min_words: int
    # This use case knows the stage names and their numbering, so it opens and
    # closes them; the source only counts windows inside stage 2.
    progress: ProgressReporter = field(default_factory=NullProgress)
    # False when a caller (the ingest) already opened a stage around this call:
    # then only detail/note/set_total/advance are reported, never plan/stages.
    own_stages: bool = True

    def _begin(self, index: int) -> None:
        if self.own_stages:
            self.progress.begin_stage(_STAGE_LABELS[index])

    def _end(self) -> None:
        if self.own_stages:
            self.progress.end_stage()

    def __call__(self, book_id: int) -> int:
        """Returns the number of edges written."""
        if self.own_stages:
            self.progress.plan(list(_STAGE_LABELS))
        self.progress.note(f"book {book_id}")

        self._begin(0)
        try:
            fragments = self.fragments.for_book(book_id)
        finally:
            self._end()

        if not fragments:
            raise SourceNotFound(
                f"book {book_id} has no fragment in Postgres — nothing to "
                f"link. Ingest it first:  POST /books/{book_id}/ingest")

        # A short fragment echoes with anything, so it is excluded from the
        # graph rather than from the index: the vectors stay, the edges do not.
        long_enough = {
            f.key for f in fragments if f.word_count >= self.min_words
        }
        self.progress.note(
            f"{len(fragments)} fragments · {len(long_enough)} long enough")

        self._begin(1)
        try:
            hits = self.source.hits_for_book(
                book_id, k=self.k, min_score=self.min_score,
                min_words=self.min_words)
        finally:
            self._end()

        # Only this book's end of the edge is filtered here. The other end
        # belongs to a book with its own link job and its own floor — filtering
        # it from here would apply this book's rules to someone else's graph.
        edges = [e for e in aggregate(hits)
                 if _side_of(e, book_id) in long_enough]

        self._begin(2)
        try:
            # `Book` carries no language: it comes from the first fragment.
            book = self.books.get(book_id)
            self.graph.upsert_structure(
                {"id": book_id,
                 "title": book.title if book else "",
                 "language": fragments[0].language,
                 "year": book.publication_year if book else None},
                [_row(f) for f in fragments])
            written = self.graph.replace_echoes(book_id, edges)
        finally:
            self._end()

        self.progress.note(f"done: {written} echoes")
        return written


def _side_of(echo: Echo, book_id: int) -> str:
    """The key of this book's end of the edge."""
    prefix = f"{book_id}:"
    return echo.src_key if echo.src_key.startswith(prefix) else echo.dst_key


def _row(fragment) -> dict:
    return {"key": fragment.key, "book_id": fragment.book_id,
            "path": fragment.path, "division_path": fragment.division_path,
            "division_title": fragment.division_title, "role": fragment.role,
            "global_order": fragment.global_order,
            "word_count": fragment.word_count}
