"""Ingestion state tracking."""
from __future__ import annotations

from domain.ingestion.ingestion_state import IngestionState
from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import connect


class IngestionStateRepository:
    """Track ingestion progress and errors."""

    def mark_stage(self, book_id: int, stage: str, status: str,
                   error: str | None = None) -> None:
        """Mark a stage as completed or failed."""
        s = settings()
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO ingestion (
                        book_id, stage, status, error, chunker_version, model_version
                    )
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (book_id)
                    DO UPDATE SET
                        stage=EXCLUDED.stage,
                        status=EXCLUDED.status,
                        error=EXCLUDED.error,
                        chunker_version=EXCLUDED.chunker_version,
                        model_version=EXCLUDED.model_version,
                        updated_at=now()
                    """,
                    (book_id, stage, status, error, s.chunker_version, s.embedding_model)
                )

    def get_state(self, book_id: int) -> dict[str, tuple[str, str | None]]:
        """Get the ingestion state for a book."""
        state = {}
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT stage, status, error
                    FROM ingestion
                    WHERE book_id = %s
                    """,
                    (book_id,)
                )

                for row in cursor.fetchall():
                    state[row[0]] = (row[1], row[2])

        return state

    def completed_ids(self) -> set[int]:
        """The books whose ingestion completed in this version."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id FROM ingestion"
                " WHERE stage = 'completed' AND status = 'ok'").fetchall()
        return {row[0] for row in rows}

    def state_of(self, book_id: int) -> IngestionState | None:
        """The last recorded state of a book's ingestion, versions included.

        `get_state` above drops the two version columns, which are exactly
        what tells a resumable ingestion from an impossible one.
        """
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT stage, status, chunker_version, model_version
                      FROM ingestion
                     WHERE book_id = %s
                    """,
                    (book_id,)
                )
                row = cursor.fetchone()

        if row is None:
            return None
        return IngestionState(book_id=book_id, stage=row[0], status=row[1],
                              chunker_version=row[2], model_version=row[3])
