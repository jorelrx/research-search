"""A whole division through `FragmentRepository.page`, and stopword-only title
queries, against the real Postgres. Read-only."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.retrieval.filters import Filters
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.division_repository import (
    DivisionRepository,
)
from infrastructure.persistence.postgres.repositories.fragment_repository import (
    FragmentRepository,
)


def test_division_lists_its_whole_subtree_in_reading_order() -> None:
    total, items = FragmentRepository().page(Filters(books=[57628]), 500, 0,
                                             division="2.2.24")
    paths = [f.path for f in items]
    assert paths and all(p.startswith("2.2.24.") for p in paths)
    assert "2.2.24.f15" in paths
    assert "fly-wheel" in next(f.text for f in items if f.path == "2.2.24.f15")
    orders = [f.global_order for f in items]
    assert orders == sorted(orders)
    with connect() as connection:
        expected = connection.execute(
            "SELECT count(*) FROM fragment WHERE book_id = 57628"
            " AND (division_path = '2.2.24' OR division_path LIKE '2.2.24.%')").fetchone()[0]
    assert total == expected == len(items)


def test_division_includes_unindexable_fragments() -> None:
    with connect() as connection:
        row = connection.execute(
            "SELECT book_id, division_path, path FROM fragment WHERE NOT indexable"
            " ORDER BY book_id, global_order LIMIT 1").fetchone()
    if row is None:
        pytest.skip("no unindexable fragment in this acervo")
    book_id, division, path = row
    _, items = FragmentRepository().page(Filters(books=[book_id]), 500, 0,
                                         division=division)
    found = next(f for f in items if f.path == path)
    assert found.indexable is False


def test_like_wildcards_in_a_division_are_literal() -> None:
    total, items = FragmentRepository().page(Filters(books=[57628]), 500, 0,
                                             division="2.2_24")
    assert total == 0 and items == []


def test_has_division() -> None:
    repository = FragmentRepository()
    assert repository.has_division(57628, "2.2.24")
    assert not repository.has_division(57628, "2.2_24")


def test_will_is_a_stopword_in_english() -> None:
    repository = DivisionRepository()
    assert "english" in repository.stopword_configs("will")
    assert repository.stopword_configs("free will") == []
