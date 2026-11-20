"""Needs `docker compose up -d neo4j`. Constraints are idempotent and stay."""
from __future__ import annotations

import pytest

from infrastructure.persistence.neo4j.driver import driver
from infrastructure.provisioning import lifecycle

pytestmark = pytest.mark.live


def test_provision_creates_versioned_constraints() -> None:
    lifecycle.provision()
    lifecycle.provision()                     # idempotent
    with driver().session() as session:
        names = {row["name"] for row in session.run("SHOW CONSTRAINTS")}
    assert {"book_v_id", "fragment_v_key", "division_v_book_path"} <= names


def test_provision_creates_the_fragment_by_book_index() -> None:
    lifecycle.provision()
    with driver().session() as session:
        indexes = {row["name"]: row for row in session.run("SHOW INDEXES")}
    assert "fragment_v_book" in indexes
    index = indexes["fragment_v_book"]
    assert list(index["labelsOrTypes"]) == ["Fragment"]
    assert list(index["properties"]) == ["v", "book_id"]
