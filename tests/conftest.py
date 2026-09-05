"""Shared fixtures. The live tests write to the real database."""
from __future__ import annotations

import pytest


@pytest.fixture
def clean_book():
    """Removes book 999999 before and after, so a live test starts from nothing."""
    from infrastructure.persistence.postgres.connection import connect

    def wipe() -> None:
        with connect() as connection:
            connection.execute("DELETE FROM book WHERE id = 999999")

    wipe()
    yield 999999
    wipe()
