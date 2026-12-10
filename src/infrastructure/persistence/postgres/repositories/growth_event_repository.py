"""The growth diary. Implements `domain.growth.ports.GrowthEventStore`.

`growth_event` has no foreign keys to gaps or books: the diary outlives both.
Only `kind` is checked, against the `growth_event_kind` vocabulary."""
from __future__ import annotations

from psycopg.types.json import Jsonb

from domain.growth.diary import GrowthEvent
from infrastructure.persistence.postgres.connection import connect


class GrowthEventRepository:
    def add(self, cycle_job_id: str, events: list[GrowthEvent]) -> int:
        if not events:
            return 0
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO growth_event (cycle_job_id, kind, gap_id, book_id, data)"
                    " VALUES (%s, %s, %s, %s, %s)",
                    [(cycle_job_id, e.kind, e.gap_id, e.book_id, Jsonb(e.data))
                     for e in events])
        return len(events)

    def for_cycle(self, cycle_job_id: str) -> list[dict]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, ts, kind, gap_id, book_id, data FROM growth_event"
                " WHERE cycle_job_id = %s ORDER BY id", (cycle_job_id,)).fetchall()
        return [{"id": r[0], "ts": r[1], "kind": r[2], "gap_id": r[3], "book_id": r[4],
                 "data": r[5]} for r in rows]

    def counts(self, cycle_job_ids: list[str]) -> dict[str, int]:
        if not cycle_job_ids:
            return {}
        with connect() as connection:
            rows = connection.execute(
                "SELECT cycle_job_id, count(*) FROM growth_event"
                " WHERE cycle_job_id = ANY(%s) GROUP BY cycle_job_id",
                (list(cycle_job_ids),)).fetchall()
        return {r[0]: r[1] for r in rows}

    def for_gap(self, gap_id: int, limit: int = 200) -> list[dict]:
        """The newest `limit` events of the gap, oldest first."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, ts, kind, gap_id, book_id, data FROM growth_event"
                " WHERE gap_id = %s ORDER BY id DESC LIMIT %s", (gap_id, limit)).fetchall()
        return [{"id": r[0], "ts": r[1], "kind": r[2], "gap_id": r[3], "book_id": r[4],
                 "data": r[5]} for r in reversed(rows)]
