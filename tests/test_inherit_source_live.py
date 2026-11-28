"""PostgresInheritSource against a throwaway source database (acervo 0.0.97).

The fixture creates `acervo_v0_0_97` on the real server, applies the schema,
seeds four books and drops the database afterwards, whatever the outcome. It
only ever touches 0.0.97, and refuses to run if that database already exists.
"""
from __future__ import annotations

import dataclasses

import psycopg
import pytest
from psycopg import sql as pgsql

from domain.growth.inheritance import InheritedBook, UnknownVersion
from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.repositories.inherit_source import (
    PostgresInheritSource,
)
from infrastructure.provisioning.schema import _SCHEMA_PATH

pytestmark = pytest.mark.live

_SOURCE_VERSION = "0.0.97"
_SOURCE_DATABASE = "acervo_v0_0_97"


def _seed(connection: psycopg.Connection) -> None:
    connection.execute(_SCHEMA_PATH.read_text(encoding="utf-8"))
    for book_id, stage in ((1, "completed"), (2, "completed"), (3, "completed"),
                           (4, "vectors")):
        connection.execute("INSERT INTO book (id, work_key, title) VALUES (%s, %s, %s)",
                           (book_id, f"work-{book_id}", f"Book {book_id}"))
        connection.execute(
            "INSERT INTO ingestion (book_id, stage, status, chunker_version, model_version)"
            " VALUES (%s, %s, 'ok', 'test', 'test')", (book_id, stage))
    connection.execute("INSERT INTO growth_book (book_id, origin, completed_day)"
                       " VALUES (1, 'demand', current_date)")


@pytest.fixture
def source(isolated_instance):
    s = dataclasses.replace(settings(), acervo_version=_SOURCE_VERSION)
    assert s.postgres_database == _SOURCE_DATABASE
    database = pgsql.Identifier(_SOURCE_DATABASE)
    with psycopg.connect(s.postgres_admin_dsn, autocommit=True,
                         connect_timeout=10) as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                         (_SOURCE_DATABASE,)).fetchone():
            pytest.fail(f"{_SOURCE_DATABASE} already exists; refusing to touch it")
        admin.execute(pgsql.SQL("CREATE DATABASE {}").format(database))
    try:
        with psycopg.connect(s.postgres_dsn, connect_timeout=10) as connection:
            _seed(connection)
        yield _SOURCE_VERSION
    finally:
        with psycopg.connect(s.postgres_admin_dsn, autocommit=True,
                             connect_timeout=10) as admin:
            admin.execute(pgsql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                database))


def test_the_source_lists_its_completed_books_with_their_growth_origin(source):
    assert PostgresInheritSource().exists(source) is True
    assert PostgresInheritSource().books(source) == [
        InheritedBook(1, "demand"), InheritedBook(2, None), InheritedBook(3, None)]


def test_the_source_connection_refuses_writes(source):
    with PostgresInheritSource().read_only(source) as connection:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            connection.execute("DELETE FROM growth_book")


def test_the_source_connection_refuses_writes_even_in_autocommit(source):
    with PostgresInheritSource().read_only(source) as connection:
        connection.autocommit = True
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            connection.execute("DELETE FROM growth_book")
    with PostgresInheritSource().read_only(source) as connection:
        assert connection.execute("SELECT count(*) FROM growth_book").fetchone()[0] == 1


def test_a_version_without_a_database_is_unknown(isolated_instance):
    assert PostgresInheritSource().exists("0.0.96") is False
    with pytest.raises(UnknownVersion):
        PostgresInheritSource().books("0.0.96")
