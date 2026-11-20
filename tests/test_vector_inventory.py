"""What Qdrant already holds for a book, read without moving a vector.

Two things here have no fake-proof alternative and are pinned on purpose: the
scroll must follow `next_page_offset` (a single page would silently under-count
a long book, and under-counting means re-encoding), and the deletion must
address points by id — the payload has no index on `path`, and creating one on
an existing collection is not something `create_collections` does.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from infrastructure.embeddings.bge_m3 import point_id
from infrastructure.persistence.qdrant.repositories import fragment_vector_repository
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)


def _point(path: str):
    return SimpleNamespace(payload={"path": path})


class FakeQdrant:
    """Answers `scroll` from a queue of (points, next_offset) pages."""

    def __init__(self, pages) -> None:
        self.pages = list(pages)
        self.scroll_calls: list[dict] = []
        self.deleted: dict | None = None

    def scroll(self, **kwargs):
        self.scroll_calls.append(kwargs)
        return self.pages.pop(0)

    def delete(self, **kwargs) -> None:
        self.deleted = kwargs


@pytest.fixture
def qdrant(monkeypatch):
    def install(pages):
        fake = FakeQdrant(pages)
        monkeypatch.setattr(fragment_vector_repository, "client", lambda: fake)
        return fake
    return install


def test_windows_are_counted_per_fragment_path(qdrant) -> None:
    fake = qdrant([([_point("2.f1"), _point("2.f1"), _point("2.f2")], None)])

    assert FragmentVectorRepository().existing_windows(1656) == {"2.f1": 2, "2.f2": 1}


def test_a_book_with_no_vectors_is_an_empty_inventory(qdrant) -> None:
    qdrant([([], None)])

    assert FragmentVectorRepository().existing_windows(1656) == {}


def test_the_scroll_follows_the_offset_until_it_runs_out(qdrant) -> None:
    fake = qdrant([
        ([_point("2.f1"), _point("2.f1")], "page-2"),
        ([_point("2.f1"), _point("2.f2")], None),
    ])

    counts = FragmentVectorRepository().existing_windows(1656)

    assert counts == {"2.f1": 3, "2.f2": 1}
    assert len(fake.scroll_calls) == 2
    assert fake.scroll_calls[0]["offset"] is None
    assert fake.scroll_calls[1]["offset"] == "page-2"


def test_the_scroll_asks_for_no_vectors_and_one_payload_field(qdrant) -> None:
    """This runs before every resumable stage 4; the vectors are the whole
    point of not moving anything."""
    fake = qdrant([([], None)])

    FragmentVectorRepository().existing_windows(1656)

    assert fake.scroll_calls[0]["with_vectors"] is False
    assert fake.scroll_calls[0]["with_payload"] == ["path"]


def test_deleting_windows_addresses_every_point_by_id(qdrant) -> None:
    points = [SimpleNamespace(id=point_id(f"1656:{path}#{index}"), payload={"path": path})
              for path, count in {"2.f1": 2, "2.f9": 1}.items()
              for index in range(count)]
    fake = qdrant([(points, None)])

    FragmentVectorRepository().delete_windows(1656, {"2.f1": 2, "2.f9": 1})

    assert fake.deleted is not None
    assert set(fake.deleted["points_selector"].points) == {
        point_id("1656:2.f1#0"),
        point_id("1656:2.f1#1"),
        point_id("1656:2.f9#0"),
    }


def test_deleting_nothing_touches_qdrant_at_all(qdrant) -> None:
    fake = qdrant([])

    FragmentVectorRepository().delete_windows(1656, {})

    assert fake.deleted is None


def test_deletion_removes_the_actual_ids_even_when_indices_have_gaps(qdrant):
    actual = point_id("1656:2.f1#7")
    fake = qdrant([([SimpleNamespace(id=actual, payload={"path": "2.f1"})], None)])
    FragmentVectorRepository().delete_windows(1656, {"2.f1": 1})
    assert fake.deleted["points_selector"].points == [actual]


def test_only_contiguous_windows_from_the_expected_generation_are_reusable(qdrant):
    def point(path, index, fingerprint):
        return SimpleNamespace(payload={
            "path": path, "window_index": index, "fingerprint": fingerprint})

    qdrant([
        ([point("good", 0, "a"), point("mixed", 0, "a"),
          point("gap", 1, "a"), _point("legacy")], "next"),
        ([point("good", 1, "a"), point("mixed", 1, "old")], None),
    ])
    result = FragmentVectorRepository().matching_windows(
        11, {path: "a" for path in ("good", "mixed", "gap", "legacy")})
    assert result == {"good": 2}
