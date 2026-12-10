"""Each ingestion version lives in its own stores.

Re-ingesting under a new version must never overwrite what an older one
stored: `ACERVO_VERSION` picks the Postgres database and the two Qdrant
collections. `1.0` is what existed before versions did, so it keeps the
original names and nothing has to move.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from infrastructure.config import settings as config
from infrastructure.config.settings import Settings


def _with(**changes) -> Settings:
    return replace(Settings(), **changes)


def test_the_legacy_version_keeps_the_original_stores() -> None:
    s = _with(acervo_version="1.0",
              postgres_base_dsn="postgresql://acervo:acervo@localhost:5432/acervo")

    assert s.postgres_database == "acervo"
    assert s.postgres_dsn == "postgresql://acervo:acervo@localhost:5432/acervo"
    assert s.fragments_collection == "fragments"
    assert s.books_collection == "books"


def test_a_new_version_gets_its_own_database_and_collections() -> None:
    s = _with(acervo_version="1.0.1",
              postgres_base_dsn="postgresql://u:p@db.local:5433/acervo?sslmode=disable")

    assert s.postgres_database == "acervo_v1_0_1"
    assert s.postgres_dsn == "postgresql://u:p@db.local:5433/acervo_v1_0_1?sslmode=disable"
    assert s.fragments_collection == "fragments_v1_0_1"
    assert s.books_collection == "books_v1_0_1"


def test_concepts_collection_follows_the_version() -> None:
    assert _with(acervo_version="1.1.0").concepts_collection == "concepts_v1_1_0"
    assert _with(acervo_version="1.0").concepts_collection == "concepts"


def test_claims_collection_follows_the_version() -> None:
    assert _with(acervo_version="0.0.98").claims_collection == "claims_v0_0_98"
    assert _with(acervo_version="1.0").claims_collection == "claims"


def test_the_maintenance_dsn_points_at_the_postgres_database() -> None:
    s = _with(acervo_version="1.0.2",
              postgres_base_dsn="postgresql://u:p@db.local:5433/acervo")

    assert s.postgres_admin_dsn == "postgresql://u:p@db.local:5433/postgres"


def test_without_the_variable_the_code_s_own_version_is_used(monkeypatch) -> None:
    monkeypatch.delenv("ACERVO_VERSION", raising=False)

    assert Settings().acervo_version == config.ACERVO_VERSION == "1.2.0"


def test_the_variable_selects_the_version(monkeypatch) -> None:
    monkeypatch.setenv("ACERVO_VERSION", "1.0")

    assert Settings().fragments_collection == "fragments"


@pytest.mark.parametrize("bad", ["", "v1.0.1", "1", "1.0.1-beta", "1.0;drop"])
def test_a_malformed_version_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="ACERVO_VERSION"):
        _with(acervo_version=bad)
