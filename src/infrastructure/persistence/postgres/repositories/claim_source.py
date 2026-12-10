"""The claims, read for the claim index (spec 6.3, B2). Read-only."""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect


class PostgresClaimSource:
    """Implements domain.retrieval.ports.ClaimSource."""

    def claims_by_ids(self, ids: list[int]) -> list[tuple[int, int, str, str]]:
        if not ids:
            return []
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, book_id, path, text_pt FROM claim"
                " WHERE id = ANY(%s) ORDER BY id", (list(ids),)).fetchall()
        return [(int(cid), int(book_id), path, text) for cid, book_id, path, text in rows]

    def ids(self) -> set[int]:
        with connect() as connection:
            rows = connection.execute("SELECT id FROM claim").fetchall()
        return {int(row[0]) for row in rows}
