"""The echo source must never return a hit inside the queried book.

Live by necessity: it asserts a property of the real index. Skips when there
is no Qdrant or fewer than two books ingested, so a checkout with no stack up
is never blocked.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.thoughts.echo import book_of
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.echo_source import QdrantEchoSource
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.config.settings import settings


@pytest.fixture(autouse=True)
def _served_version(monkeypatch):
    # The code's own version (the development acervo); read-only queries only.
    monkeypatch.delenv("ACERVO_VERSION", raising=False)
    settings.cache_clear()
    yield
    monkeypatch.undo()
    settings.cache_clear()


def _two_books_or_skip() -> list[int]:
    try:
        names = {c.name for c in client().get_collections().collections}
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Qdrant: {error}")
    if settings().fragments_collection not in names:
        pytest.skip("fragments collection missing")
    found, offset = client().scroll(
        collection_name=settings().fragments_collection,
        limit=2000, offset=None, with_payload=["book_id"], with_vectors=False)
    books = sorted({p.payload["book_id"] for p in found})
    if len(books) < 2:
        pytest.skip(f"fewer than two books in {settings().fragments_collection}")
    return books


def test_hits_never_come_from_the_queried_book():
    books = _two_books_or_skip()
    book = books[0]
    hits = QdrantEchoSource().hits_for_book(
        book, k=5, min_score=0.0, min_words=0)
    assert hits, "expected at least one cross-book neighbour"
    assert all(book_of(hit.src_key) == book for hit in hits)
    assert all(book_of(hit.dst_key) != book for hit in hits)


def test_every_hit_names_a_window_of_the_queried_book():
    books = _two_books_or_skip()
    book = books[0]
    paths = set(FragmentVectorRepository().existing_windows(book))
    hits = QdrantEchoSource().hits_for_book(
        book, k=3, min_score=0.0, min_words=0)
    assert all(hit.src_key.split(":", 1)[1] in paths for hit in hits)
