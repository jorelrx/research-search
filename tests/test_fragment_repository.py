"""FragmentRepository: the SELECT list and the positional unpacking must agree.

Both read paths build a `Fragment` by indexing the row — `text=row[7],
type=row[9], role=row[10]`. Nothing ties those numbers to the SELECT above
them, so dropping or reordering a single column silently shifts every field
after it: `type` starts receiving `role`, `language` receives `fts_config`.
No exception is raised; the repository just returns wrong data.

Every column in the projection is named exactly like the `Fragment` attribute
it feeds, which is what makes the invariant checkable without a database: feed
a row whose value at position i IS the column name at position i, and every
attribute must come back holding its own name.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from domain.chunking.fragment import Fragment
from infrastructure.persistence.postgres.repositories import fragment_repository
from infrastructure.persistence.postgres.repositories.fragment_repository import (
    FragmentRepository,
)

# Columns the constructor does not take straight from the row: it substitutes a
# default when the JSONB comes back NULL, so an identity check would compare
# against the fallback rather than against the row.
_DEFAULTED = {"structure"}


def _selected_columns(sql: str) -> list[str]:
    """The projection of a SELECT, in order."""
    body = re.search(r"SELECT\s+(.*?)\s+FROM", sql, re.DOTALL | re.IGNORECASE)
    assert body, f"no SELECT ... FROM found in:\n{sql}"
    return [column.strip() for column in body.group(1).split(",")]


def _inserted_columns(sql: str) -> list[str]:
    """The column list of an INSERT, in order."""
    body = re.search(r"INSERT INTO fragment\s*\((.*?)\)", sql, re.DOTALL | re.IGNORECASE)
    assert body, f"no INSERT INTO fragment (...) found in:\n{sql}"
    return [column.strip() for column in body.group(1).split(",")]


def _install(monkeypatch, execute, **cursor_methods):
    """Point the repository's `connect` at a cursor made of the given callables.

    `_marks_for_book` queries `fragment_mark` through `connection.execute(...)`
    directly rather than a cursor — a second, unrelated round-trip the mark
    attachment added in every read path. The connection-level `execute` below
    answers it with nothing, so it never touches the `execute`/`cursor_methods`
    the caller passed in for the fragment-table assertions above.
    """
    @contextmanager
    def cursor():
        yield SimpleNamespace(execute=execute, **cursor_methods)

    @contextmanager
    def fake_connect():
        yield SimpleNamespace(
            cursor=cursor,
            execute=lambda sql, params=None: SimpleNamespace(fetchall=list),
        )

    monkeypatch.setattr(fragment_repository, "connect", fake_connect)


@pytest.fixture
def self_describing_postgres(monkeypatch):
    """Answers every SELECT with one row holding each column's own name.

    Returns the list of projections seen, so the assertion is driven by the
    repository's own SQL and keeps holding as columns come and go.
    """
    seen: list[list[str]] = []

    def execute(sql, params=None):
        seen.append(_selected_columns(sql))

    _install(
        monkeypatch, execute,
        fetchone=lambda: tuple(seen[-1]),
        fetchall=lambda: [tuple(seen[-1])],
    )
    return seen


def _assert_each_column_landed_in_its_own_field(fragment, columns):
    for column in columns:
        if column in _DEFAULTED:
            continue
        assert getattr(fragment, column) == column, (
            f"column {column!r} did not reach Fragment.{column} — got "
            f"{getattr(fragment, column)!r}. The SELECT list and the row[i] "
            f"indices below it have drifted apart."
        )


def test_get_many_maps_every_selected_column_to_its_own_field(self_describing_postgres):
    fragments = FragmentRepository().get_many(["11:1.f1"])

    assert len(fragments) == 1
    _assert_each_column_landed_in_its_own_field(fragments[0], self_describing_postgres[0])


def test_neighbours_maps_every_selected_column_to_its_own_field(self_describing_postgres):
    fragments = FragmentRepository().neighbours(book_id=11, global_order=5, radius=2)

    assert len(fragments) == 1
    _assert_each_column_landed_in_its_own_field(fragments[0], self_describing_postgres[0])


def test_for_book_maps_every_selected_column_to_its_own_field(self_describing_postgres):
    fragments = FragmentRepository().for_book(11)

    assert len(fragments) == 1
    _assert_each_column_landed_in_its_own_field(fragments[0], self_describing_postgres[0])


def test_every_read_path_selects_the_same_columns(self_describing_postgres):
    """Three paths duplicate the projection; it must not diverge."""
    FragmentRepository().get_many(["11:1.f1"])
    FragmentRepository().neighbours(book_id=11, global_order=5, radius=2)
    FragmentRepository().for_book(11)

    assert self_describing_postgres[0] == self_describing_postgres[1]
    assert self_describing_postgres[1] == self_describing_postgres[2]


def test_for_book_reads_in_reading_order(monkeypatch):
    """`ReindexBook` writes windows in the order it gets fragments; a shuffled
    read would still be correct, and impossible to compare between runs."""
    seen: list[str] = []
    _install(monkeypatch, lambda sql, params=None: seen.append(sql),
             fetchall=list, fetchone=lambda: None)

    FragmentRepository().for_book(11)

    assert "ORDER BY global_order" in seen[0]


def test_every_column_read_back_is_also_written(monkeypatch):
    """A column that is selected but never inserted comes back NULL for every row."""
    written: list[str] = []
    read: list[str] = []

    def execute(sql, params=None):
        if "INSERT INTO fragment" in sql:
            written.extend(_inserted_columns(sql))
        elif "SELECT" in sql:
            read.extend(_selected_columns(sql))

    _install(monkeypatch, execute, fetchone=lambda: None, fetchall=list)

    repository = FragmentRepository()
    repository.save_many([_a_fragment()])
    repository.get_many(["11:1.f1"])

    assert set(read) <= set(written), (
        f"selected but never inserted: {sorted(set(read) - set(written))}")


def _a_fragment() -> Fragment:
    return Fragment(
        book_id=11, path="1.f1", work_key="alice|carroll", global_order=0,
        text="Curiouser and curiouser!",
    )
