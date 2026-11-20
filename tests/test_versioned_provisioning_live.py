"""`provision()` builds a whole new acervo for a version that has none yet.

Runs against the real servers with a throwaway version, and removes what it
created — the database and both collections — whatever the outcome.
"""
from __future__ import annotations

import psycopg
import pytest

_VERSION = "0.0.99"


@pytest.fixture
def throwaway_version(monkeypatch):
    from infrastructure.config import settings as config
    from infrastructure.persistence.postgres.connection import close_pool
    from infrastructure.persistence.qdrant.client import client

    monkeypatch.setenv("ACERVO_VERSION", _VERSION)
    close_pool()
    config.settings.cache_clear()
    s = config.settings()
    try:
        yield s
    finally:
        close_pool()
        with psycopg.connect(s.postgres_admin_dsn, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{s.postgres_database}" WITH (FORCE)')
        existing = {c.name for c in client().get_collections().collections}
        for name in (s.fragments_collection, s.books_collection):
            if name in existing:
                client().delete_collection(name)
        monkeypatch.delenv("ACERVO_VERSION")
        config.settings.cache_clear()


@pytest.mark.live
def test_provision_creates_the_version_s_database_and_collections(throwaway_version) -> None:
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.qdrant.client import client
    from infrastructure.provisioning import lifecycle

    s = throwaway_version
    assert s.postgres_database == "acervo_v0_0_99"

    lifecycle.provision()

    with connect() as connection:
        name = connection.execute("SELECT current_database()").fetchone()[0]
        version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
    assert (name, version) == ("acervo_v0_0_99", "5.0")
    names = {c.name for c in client().get_collections().collections}
    assert {"fragments_v0_0_99", "books_v0_0_99"} <= names


@pytest.mark.live
def test_start_waits_for_the_server_not_for_a_database_it_has_yet_to_create(
        throwaway_version, monkeypatch) -> None:
    from infrastructure.provisioning import lifecycle

    # The database cannot answer before provision() creates it; waiting on
    # it would only ever time out.
    monkeypatch.setattr(lifecycle, "MAX_WAIT", 6)

    lifecycle.start()


@pytest.mark.live
def test_provision_is_idempotent_for_an_existing_version(throwaway_version) -> None:
    from infrastructure.provisioning import lifecycle

    lifecycle.provision()
    lifecycle.provision()
