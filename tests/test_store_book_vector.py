"""One embed per book. The zero-vector guard applies here as it does to
fragments — the failure mode is identical and silent."""
from __future__ import annotations

import pytest

from application.vector_store.store_book_vector import StoreBookVector
from domain.documents.book import BookMetadata
from shared.exceptions import ZeroDenseVector


class FakeMetadata:
    def __init__(self, entries: dict[int, BookMetadata]) -> None:
        self.entries = entries

    def metadata_for(self, book_id: int) -> BookMetadata | None:
        return self.entries.get(book_id)

    def all_ids(self) -> list[int]:
        return sorted(self.entries)


class FakeWriter:
    def __init__(self, stored: set[int] | None = None) -> None:
        self.written: list[tuple[int, list[float], dict, dict]] = []
        self._stored = stored or set()

    def upsert_book(self, book_id, dense, sparse, payload) -> None:
        self.written.append((book_id, dense, sparse, payload))

    def delete_book(self, book_id: int) -> None:
        self._stored.discard(book_id)

    def stored_ids(self) -> set[int]:
        return set(self._stored)


class FakeModel:
    def __init__(self, dense: list[float] | None = None) -> None:
        self.dense = dense if dense is not None else [0.1] * 4
        self.seen: list[str] = []

    def encode_documents(self, texts):
        self.seen.extend(texts)
        return [list(self.dense) for _ in texts], [{1: 0.5} for _ in texts]

    def encode_query(self, text):
        return list(self.dense), {1: 0.5}


def _entry(book_id: int = 2680) -> BookMetadata:
    return BookMetadata(id=book_id, title="Meditations", subtitle="",
                        authors=["Marcus Aurelius"],
                        subjects=["Ethics", "Stoics"], languages=["en"])


def test_writes_one_point_carrying_the_catalogue_payload() -> None:
    writer, model = FakeWriter(), FakeModel()
    store = StoreBookVector(FakeMetadata({2680: _entry()}), writer, model)

    assert store(2680) is True
    book_id, dense, sparse, payload = writer.written[0]
    assert book_id == 2680
    assert dense == [0.1] * 4
    assert payload["title"] == "Meditations"
    assert payload["authors"] == ["Marcus Aurelius"]
    assert payload["language"] == "en"
    assert payload["subjects"] == ["Ethics", "Stoics"]


def test_the_embedded_text_carries_author_and_subjects() -> None:
    model = FakeModel()
    store = StoreBookVector(FakeMetadata({2680: _entry()}), FakeWriter(), model)
    store(2680)
    assert "Marcus Aurelius" in model.seen[0]
    assert "Stoics" in model.seen[0]


def test_a_book_with_no_metadata_row_writes_nothing() -> None:
    writer = FakeWriter()
    store = StoreBookVector(FakeMetadata({}), writer, FakeModel())
    assert store(404) is False
    assert writer.written == []


def test_a_zero_norm_vector_is_refused_before_it_is_written() -> None:
    writer = FakeWriter()
    store = StoreBookVector(FakeMetadata({2680: _entry()}), writer,
                            FakeModel(dense=[0.0, 0.0, 0.0, 0.0]))
    with pytest.raises(ZeroDenseVector):
        store(2680)
    assert writer.written == []


def test_missing_lists_only_books_without_a_vector() -> None:
    metadata = FakeMetadata({11: _entry(11), 2680: _entry(2680)})
    store = StoreBookVector(metadata, FakeWriter(stored={11}), FakeModel())
    assert store.missing() == [2680]
