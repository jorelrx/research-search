"""Ingestion state tracking."""
from __future__ import annotations

from infrastructure.persistence.legacy_names import column as c, table as t
from infrastructure.persistence.postgres.connection import connect


class IngestionStateRepository:
    """Track ingestion progress and errors."""

    def mark_stage(self, book_id: int, stage: str, status: str,
                   error: str | None = None) -> None:
        """Mark a stage as completed or failed."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {t('ingestion')} (
                        {c('book_id')}, {c('stage')}, {c('status')}, {c('error')}
                    )
                    VALUES (%s,%s,%s,%s)
                    ON CONFLICT ({c('book_id')}, {c('stage')})
                    DO UPDATE SET
                        {c('status')}=EXCLUDED.{c('status')},
                        {c('error')}=EXCLUDED.{c('error')}
                    """,
                    (book_id, stage, status, error)
                )

    def get_state(self, book_id: int) -> dict[str, tuple[str, str | None]]:
        """Get the ingestion state for a book."""
        state = {}
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('stage')}, {c('status')}, {c('error')}
                    FROM {t('ingestion')}
                    WHERE {c('book_id')} = %s
                    """,
                    (book_id,)
                )
                
                for row in cursor.fetchall():
                    state[row[0]] = (row[1], row[2])
        
        return state
