"""RemoveBook: delete a book from every store, in the order that leaves no
orphan.

The catalogue vector in Qdrant's `books` collection lives outside the
fragment-vector writer entirely (BookVectorWriter, not VectorWriter) and was
missing from the deletion fan-out: a removed book kept surfacing in
`/books/search` forever, with no way to clean it up short of a manual Qdrant
edit. These tests pin the fix: `book_vectors.delete_book` is called, before
Postgres loses the row that would let it be found again.
"""
from __future__ import annotations

from application.ingestion.remove_book import RemoveBook


class RecordingVectors:
    def __init__(self) -> None:
        self.deleted: list[int] = []

    def delete_for_book(self, book_id: int) -> None:
        self.deleted.append(book_id)


class RecordingBookVectors:
    def __init__(self) -> None:
        self.deleted: list[int] = []

    def delete_book(self, book_id: int) -> None:
        self.deleted.append(book_id)

    def upsert_book(self, book_id, dense, sparse, payload) -> None:
        raise AssertionError("removal never writes")

    def stored_ids(self) -> set[int]:
        raise AssertionError("removal never reads")


class RecordingFragments:
    def __init__(self) -> None:
        self.deleted: list[int] = []

    def delete_for_book(self, book_id: int) -> None:
        self.deleted.append(book_id)


class RecordingBooks:
    def __init__(self) -> None:
        self.deleted: list[int] = []

    def delete(self, book_id: int) -> None:
        self.deleted.append(book_id)


def _remove_book() -> tuple[RemoveBook, RecordingVectors, RecordingBookVectors,
                             RecordingFragments, RecordingBooks]:
    vectors, book_vectors = RecordingVectors(), RecordingBookVectors()
    fragments, books = RecordingFragments(), RecordingBooks()
    remove = RemoveBook(vectors=vectors, fragments=fragments, books=books,
                         book_vectors=book_vectors)
    return remove, vectors, book_vectors, fragments, books


def test_the_catalogue_vector_is_deleted_too() -> None:
    """The finding this test exists for: without this call the book's point
    in the `books` Qdrant collection outlives the book everywhere else."""
    remove, _, book_vectors, _, _ = _remove_book()

    remove(11)

    assert book_vectors.deleted == [11]


def test_every_store_is_touched() -> None:
    remove, vectors, book_vectors, fragments, books = _remove_book()

    remove(11)

    assert vectors.deleted == [11]
    assert book_vectors.deleted == [11]
    assert fragments.deleted == [11]
    assert books.deleted == [11]


def test_qdrant_is_cleared_before_postgres_loses_the_row() -> None:
    """Same order principle the docs already state: Qdrant first, then
    Postgres, so a crash mid-removal never leaves an unreachable orphan."""
    order: list[str] = []

    class OrderedVectors(RecordingVectors):
        def delete_for_book(self, book_id: int) -> None:
            order.append("fragment_vectors")
            super().delete_for_book(book_id)

    class OrderedBookVectors(RecordingBookVectors):
        def delete_book(self, book_id: int) -> None:
            order.append("book_vector")
            super().delete_book(book_id)

    class OrderedFragments(RecordingFragments):
        def delete_for_book(self, book_id: int) -> None:
            order.append("fragments")
            super().delete_for_book(book_id)

    class OrderedBooks(RecordingBooks):
        def delete(self, book_id: int) -> None:
            order.append("book_row")
            super().delete(book_id)

    remove = RemoveBook(vectors=OrderedVectors(), fragments=OrderedFragments(),
                         books=OrderedBooks(), book_vectors=OrderedBookVectors())

    remove(11)

    assert order.index("book_vector") < order.index("book_row")
    assert order.index("fragment_vectors") < order.index("book_row")


def test_remove_clears_graph_first() -> None:
    order: list[str] = []

    class Graph:
        def delete_for_book(self, book_id: int) -> None:
            order.append("graph")

    class V(RecordingVectors):
        def delete_for_book(self, book_id: int) -> None:
            order.append("vectors")

    remove = RemoveBook(vectors=V(), fragments=RecordingFragments(),
                        books=RecordingBooks(), book_vectors=RecordingBookVectors(),
                        graph=Graph())
    remove(11)
    assert order == ["graph", "vectors"]


def test_remove_survives_graph_down() -> None:
    class Graph:
        def delete_for_book(self, book_id: int) -> None:
            raise ConnectionError("neo4j down")

    books = RecordingBooks()
    remove = RemoveBook(vectors=RecordingVectors(), fragments=RecordingFragments(),
                        books=books, book_vectors=RecordingBookVectors(),
                        graph=Graph())
    remove(11)
    assert books.deleted == [11]
