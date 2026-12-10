"""What a new acervo version inherits from an older one, decided without I/O."""
from __future__ import annotations

import psycopg
import pytest

from domain.growth.inheritance import InheritedBook, plan_inheritance
from infrastructure.persistence.postgres.repositories.inherit_source import (
    PostgresInheritSource,
)


def test_growth_books_keep_their_origin_and_the_rest_ingest_plainly():
    plan = plan_inheritance([InheritedBook(3, "citation"), InheritedBook(1, None),
                             InheritedBook(2, "user")],
                            present=set(), queued=set())
    assert plan.growth == [InheritedBook(3, "citation")]
    assert plan.plain == [1, 2]
    assert plan.skipped == []


def test_books_present_or_queued_are_skipped():
    plan = plan_inheritance([InheritedBook(1, None), InheritedBook(2, "demand"),
                             InheritedBook(3, None)],
                            present={1}, queued={2})
    assert plan.skipped == [1, 2]
    assert plan.plain == [3]
    assert plan.growth == []


def test_a_malformed_version_is_refused_before_any_connection(monkeypatch):
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: pytest.fail("connected"))
    with pytest.raises(ValueError):
        PostgresInheritSource().exists("1.0;drop")
