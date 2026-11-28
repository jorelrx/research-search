"""Another acervo version's database, read and never written.

The source of an inheritance may well be the production acervo (since
2026-11-28 1.1.0 serves the forge and 1.2.0 inherits it), so this adapter
never writes to it and never goes through the pool, which belongs to this process's own
version: every connection is its own `psycopg.connect`, read-only for the
whole session (`default_transaction_read_only`) and for every transaction it
begins (`read_only`). A version string is validated by `Settings` before it
becomes a database name, so it cannot carry SQL or anything but digits and
dots.
"""
from __future__ import annotations

import dataclasses
from contextlib import contextmanager
from typing import Iterator

import psycopg

from domain.growth.inheritance import InheritedBook, UnknownVersion
from infrastructure.config.settings import Settings, settings

_CONNECT_TIMEOUT = 5
_READ_ONLY_SESSION = "-c default_transaction_read_only=on"


def _settings(version: str) -> Settings:
    """This process's settings pointed at `version`; `ValueError` when the
    version is malformed (the settings' own check)."""
    return dataclasses.replace(settings(), acervo_version=version)


class PostgresInheritSource:
    """Reads the completed books of another version and their growth origin."""

    def exists(self, version: str) -> bool:
        s = _settings(version)
        with psycopg.connect(s.postgres_admin_dsn, connect_timeout=_CONNECT_TIMEOUT,
                             options=_READ_ONLY_SESSION) as admin:
            admin.read_only = True
            row = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                                (s.postgres_database,)).fetchone()
        return row is not None

    @contextmanager
    def read_only(self, version: str) -> Iterator[psycopg.Connection]:
        """A connection of its own to `version`'s database that refuses writes."""
        s = _settings(version)
        with psycopg.connect(s.postgres_dsn, connect_timeout=_CONNECT_TIMEOUT,
                             options=_READ_ONLY_SESSION) as connection:
            connection.read_only = True
            yield connection

    def books(self, version: str) -> list[InheritedBook]:
        if not self.exists(version):
            raise UnknownVersion(f"no database for acervo {version}")
        with self.read_only(version) as connection:
            ids = [row[0] for row in connection.execute(
                "SELECT b.id FROM book b JOIN ingestion i ON i.book_id = b.id"
                " WHERE i.stage = 'completed' AND i.status = 'ok' ORDER BY b.id")]
            origins: dict[int, str] = {}
            if connection.execute(
                    "SELECT to_regclass('growth_book')").fetchone()[0] is not None:
                origins = dict(connection.execute(
                    "SELECT book_id, origin FROM growth_book").fetchall())
        return [InheritedBook(book_id, origins.get(book_id)) for book_id in ids]
