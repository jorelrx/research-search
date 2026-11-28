"""Gaps: clusters of bad searches. Implements `domain.growth.ports.GapStore`."""
from __future__ import annotations

from domain.growth.gaps import GapCentroid
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = "id, state, label, size, created_at, updated_at"
_KEYS = ("id", "state", "label", "size", "created_at", "updated_at")


class GapRepository:
    def open_centroids(self) -> list[GapCentroid]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, centroid, size FROM gap WHERE state IN ('open', 'diagnosed') "
                "ORDER BY id").fetchall()
        return [GapCentroid(r[0], [float(x) for x in r[1]], r[2]) for r in rows]

    def create(self, search_id: int, label: str, centroid: list[float]) -> int:
        with connect() as connection:
            gap_id = connection.execute(
                "INSERT INTO gap (label, centroid, size) VALUES (%s, %s, 1) RETURNING id",
                (label, centroid)).fetchone()[0]
            connection.execute(
                "INSERT INTO gap_question (gap_id, search_id) VALUES (%s, %s)",
                (gap_id, search_id))
        return gap_id

    def attach(self, gap_id: int, search_id: int, centroid: list[float], size: int) -> None:
        with connect() as connection:
            connection.execute(
                "INSERT INTO gap_question (gap_id, search_id) VALUES (%s, %s)",
                (gap_id, search_id))
            connection.execute(
                "UPDATE gap SET centroid = %s, size = %s, updated_at = now() WHERE id = %s",
                (centroid, size, gap_id))

    def list(self, state: str | None, limit: int) -> list[dict]:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM gap WHERE (%(state)s::text IS NULL OR state = %(state)s) "
                "ORDER BY updated_at DESC, id DESC LIMIT %(limit)s",
                {"state": state, "limit": limit}).fetchall()
        return [dict(zip(_KEYS, r)) for r in rows]

    def get(self, gap_id: int) -> dict | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM gap WHERE id = %s", (gap_id,)).fetchone()
            if row is None:
                return None
            questions = connection.execute(
                """
                SELECT l.id, l.question, l.origin, l.ts,
                  (SELECT f.verdict FROM search_feedback f WHERE f.search_id = l.id
                   ORDER BY f.id DESC LIMIT 1),
                  (SELECT j.verdict FROM search_judgement j WHERE j.search_id = l.id
                   ORDER BY j.id DESC LIMIT 1)
                FROM gap_question g JOIN search_log l ON l.id = g.search_id
                WHERE g.gap_id = %s ORDER BY l.ts, l.id""", (gap_id,)).fetchall()
        out = dict(zip(_KEYS, row))
        out["questions"] = [
            {"search_id": q[0], "question": q[1], "origin": q[2], "ts": q[3],
             "feedback": q[4], "judgement": q[5]}
            for q in questions
        ]
        return out
