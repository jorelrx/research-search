"""Improvement proposals. Implements `domain.growth.ports.ImprovementStore`.

Two partial unique indexes make the cycle idempotent: one proposal per gap and
one per `(book_id, kind)`; `add` answers `None` for a duplicate of either."""
from __future__ import annotations

from psycopg.types.json import Jsonb

from domain.growth.improvements import Improvement
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = ("id, gap_id, book_id, kind, title, evidence, diagnosis, suggestion, status, note,"
            " drafted, prompt_version, provider, model, created_at, updated_at")


def _improvement(row) -> Improvement:
    return Improvement(id=row[0], gap_id=row[1], book_id=row[2], kind=row[3], title=row[4],
                       evidence=row[5], diagnosis=row[6], suggestion=row[7], status=row[8],
                       note=row[9], drafted=row[10], prompt_version=row[11], provider=row[12],
                       model=row[13], created_at=row[14], updated_at=row[15])


class ImprovementRepository:
    def add(self, imp: Improvement) -> Improvement | None:
        with connect() as connection:
            row = connection.execute(
                "INSERT INTO improvement (gap_id, book_id, kind, title, evidence)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING"
                f" RETURNING {_COLUMNS}",
                (imp.gap_id, imp.book_id, imp.kind, imp.title, Jsonb(imp.evidence))).fetchone()
        return _improvement(row) if row else None

    def get(self, improvement_id: int) -> Improvement | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM improvement WHERE id = %s",
                (improvement_id,)).fetchone()
        return _improvement(row) if row else None

    def list(self, status: str | None, limit: int) -> list[Improvement]:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM improvement"
                " WHERE (%(status)s::text IS NULL OR status = %(status)s)"
                " ORDER BY created_at DESC, id DESC LIMIT %(limit)s",
                {"status": status, "limit": limit}).fetchall()
        return [_improvement(r) for r in rows]

    def undrafted(self, limit: int) -> list[Improvement]:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM improvement WHERE NOT drafted"
                " ORDER BY draft_failures, created_at, id LIMIT %s", (limit,)).fetchall()
        return [_improvement(r) for r in rows]

    def add_draft_failure(self, improvement_id: int) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE improvement SET draft_failures = draft_failures + 1 WHERE id = %s",
                (improvement_id,))

    def set_draft(self, improvement_id: int, diagnosis: str, suggestion: str,
                  prompt_version: str, provider: str, model: str) -> Improvement | None:
        with connect() as connection:
            row = connection.execute(
                "UPDATE improvement SET diagnosis = %s, suggestion = %s, prompt_version = %s,"
                " provider = %s, model = %s, drafted = true, updated_at = now()"
                f" WHERE id = %s RETURNING {_COLUMNS}",
                (diagnosis, suggestion, prompt_version, provider, model,
                 improvement_id)).fetchone()
        return _improvement(row) if row else None

    def decide(self, improvement_id: int, status: str | None,
               note: str | None) -> Improvement | None:
        with connect() as connection:
            row = connection.execute(
                "UPDATE improvement SET status = COALESCE(%s, status),"
                " note = COALESCE(%s, note), updated_at = now()"
                f" WHERE id = %s RETURNING {_COLUMNS}",
                (status, note, improvement_id)).fetchone()
        return _improvement(row) if row else None

    def gap_ids(self) -> set[int]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT gap_id FROM improvement WHERE gap_id IS NOT NULL").fetchall()
        return {r[0] for r in rows}

    def book_kinds(self) -> set[tuple[int, str]]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id, kind FROM improvement WHERE book_id IS NOT NULL").fetchall()
        return {(r[0], r[1]) for r in rows}
