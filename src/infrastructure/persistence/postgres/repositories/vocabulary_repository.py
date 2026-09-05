"""The controlled vocabularies, read from the tables that own them."""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect


class VocabularyRepository:
    """Implements domain.documents.ports.VocabularyReader."""

    def editorial_roles(self) -> frozenset[str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT role FROM division_role WHERE editorial"
            ).fetchall()
        return frozenset(row[0] for row in rows)

    def fts_configs(self) -> dict[str, str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT code, fts_config FROM language"
            ).fetchall()
        return {row[0]: row[1] for row in rows}
