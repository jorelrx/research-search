"""ReindexBook: rebuild a book's vectors from the text already in Postgres.

The vectors died twice without the text ever being at risk — Postgres is the
source of truth and a rebuild has no business touching the network, the parser
or the coverage gate. These tests pin that: what reaches the embedder comes
from the repository, the whole book is wiped before it is rewritten, and a book
Postgres does not know is refused rather than silently reindexed as nothing.
"""
from __future__ import annotations

import pytest

from application.chunking.slice_windows import SliceWindows
from application.vector_store.reindex_book import ReindexBook
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.fragment import Fragment
from shared.exceptions import SourceNotFound


class StubBookVector:
    """ReindexBook's third stage. Records the ids it was asked to rebuild."""

    def __init__(self) -> None:
        self.rebuilt: list[int] = []

    def __call__(self, book_id: int) -> bool:
        self.rebuilt.append(book_id)
        return True


class FakeFragments:
    """Implements the read half of domain.documents.ports.FragmentReader."""

    def __init__(self, fragments: list[Fragment]) -> None:
        self.fragments = fragments
        self.asked: list[int] = []

    def for_book(self, book_id: int) -> list[Fragment]:
        self.asked.append(book_id)
        return [f for f in self.fragments if f.book_id == book_id]


class RecordingEmbedder:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_documents(self, texts: list[str]):
        self.seen.extend(texts)
        return [[1.0] for _ in texts], [{} for _ in texts]

    def encode_query(self, text: str):
        return [1.0], {}


class RecordingWriter:
    def __init__(self) -> None:
        self.upserted: list[dict] = []
        self.wiped_books: list[int] = []

    def upsert_fragments(self, fragments: list[dict]) -> int:
        self.upserted.extend(fragments)
        return sum(len(f["windows"]) for f in fragments)

    def delete_for_book(self, book_id: int) -> None:
        self.wiped_books.append(book_id)

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None:
        raise AssertionError("a rebuild wipes the book; it never reconciles")


def _fragment(path: str, order: int, book_id: int = 11,
              text: str = "Curiouser and curiouser, cried Alice.") -> Fragment:
    return Fragment(
        book_id=book_id, path=path, work_key="alice|carroll", global_order=order,
        text=text, breadcrumb="Alice's Adventures in Wonderland › Down the Rabbit-Hole",
        word_count=len(text.split()),
    )


def _reindex(fragments: list[Fragment]) -> tuple[ReindexBook, RecordingEmbedder,
                                                  RecordingWriter, FakeFragments,
                                                  StubBookVector]:
    embedder, writer = RecordingEmbedder(), RecordingWriter()
    reader = FakeFragments(fragments)
    book_vector = StubBookVector()
    # No inventory on purpose: a rebuild distrusts what is stored, which is the
    # whole reason it is being run.
    reindex = ReindexBook(
        fragments=reader,
        store_vectors=StoreVectors(
            vector_writer=writer, embedding_model=embedder,
            slicer=SliceWindows(WindowPolicy(target=40, overlap_sentences=1)),
        ),
        store_book_vector=book_vector,
    )
    return reindex, embedder, writer, reader, book_vector


def test_the_text_comes_from_postgres_and_nowhere_else() -> None:
    reindex, embedder, _, reader, _ = _reindex([_fragment("1.f1", 0)])

    reindex(11)

    assert reader.asked == [11]
    assert any("Curiouser" in window for window in embedder.seen)


def test_the_book_is_wiped_before_it_is_rewritten() -> None:
    """A rebuild that only overwrites leaves behind every point whose id no
    longer gets regenerated — exactly the orphans that made the last repair
    worse rather than better."""
    reindex, _, writer, _, _ = _reindex([_fragment("1.f1", 0)])

    reindex(11)

    assert writer.wiped_books == [11]
    assert writer.upserted


def test_only_the_requested_book_is_touched() -> None:
    reindex, _, writer, _, _ = _reindex([_fragment("1.f1", 0),
                                         _fragment("1.f1", 0, book_id=1656)])

    reindex(11)

    assert writer.wiped_books == [11]
    assert {f["book_id"] for f in writer.upserted} == {11}


def test_a_book_postgres_does_not_have_is_refused() -> None:
    """Returning 0 would report a successful rebuild of nothing."""
    reindex, _, writer, _, _ = _reindex([])

    with pytest.raises(SourceNotFound) as raised:
        reindex(999)

    assert "999" in str(raised.value)
    assert writer.wiped_books == [], "nothing may be deleted for a book we cannot rebuild"


def test_it_returns_the_number_of_points_written() -> None:
    reindex, _, writer, _, _ = _reindex([_fragment("1.f1", 0), _fragment("1.f2", 1)])

    written = reindex(11)

    assert written == sum(len(f["windows"]) for f in writer.upserted)
    assert written > 0


def test_the_book_vector_is_rebuilt_too() -> None:
    reindex, _, _, _, book_vector = _reindex([_fragment("1.f1", 0, book_id=2680)])

    reindex(2680)

    assert book_vector.rebuilt == [2680]
