"""The three writers of stage 3 must commit or fail together.

`IngestBook` writes the book row, then the structure, then the fragments —
three repositories, three `connect()` calls, three transactions today. With
`fragment.division_path` now referencing `division`, a crash between the
second and third leaves a database whose next write is rejected.
"""
from __future__ import annotations

import pytest

from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.unit_of_work import PostgresUnitOfWork


@pytest.mark.live
def test_two_writes_in_one_unit_share_a_transaction() -> None:
    with connect() as connection:
        connection.execute("DROP TABLE IF EXISTS uow_probe")
        connection.execute("CREATE TABLE uow_probe (n INTEGER)")

    with pytest.raises(RuntimeError):
        with PostgresUnitOfWork():
            with connect() as connection:
                connection.execute("INSERT INTO uow_probe VALUES (1)")
            with connect() as connection:
                connection.execute("INSERT INTO uow_probe VALUES (2)")
            raise RuntimeError("boom")

    with connect() as connection:
        rows = connection.execute("SELECT count(*) FROM uow_probe").fetchone()[0]
    assert rows == 0, "the failed unit must have rolled both inserts back"

    with connect() as connection:
        connection.execute("DROP TABLE uow_probe")


@pytest.mark.live
def test_a_successful_unit_commits_everything() -> None:
    with connect() as connection:
        connection.execute("DROP TABLE IF EXISTS uow_probe")
        connection.execute("CREATE TABLE uow_probe (n INTEGER)")

    with PostgresUnitOfWork():
        with connect() as connection:
            connection.execute("INSERT INTO uow_probe VALUES (1)")
        with connect() as connection:
            connection.execute("INSERT INTO uow_probe VALUES (2)")

    with connect() as connection:
        rows = connection.execute("SELECT count(*) FROM uow_probe").fetchone()[0]
        connection.execute("DROP TABLE uow_probe")
    assert rows == 2


@pytest.mark.live
def test_connect_outside_a_unit_still_commits_on_its_own() -> None:
    """The pooled behaviour must be unchanged for every caller that is not in a unit."""
    with connect() as connection:
        connection.execute("DROP TABLE IF EXISTS uow_probe")
        connection.execute("CREATE TABLE uow_probe (n INTEGER)")
        connection.execute("INSERT INTO uow_probe VALUES (7)")

    with connect() as connection:
        value = connection.execute("SELECT n FROM uow_probe").fetchone()[0]
        connection.execute("DROP TABLE uow_probe")
    assert value == 7
