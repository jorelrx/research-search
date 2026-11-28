"""Attempts to bring a book in, and the books growth brought.
Implements `domain.growth.ports.GrowthBooks`."""
from __future__ import annotations

from dataclasses import asdict
from datetime import date

from psycopg.types.json import Jsonb

from domain.growth.books import Attempt, Candidate
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = ("id", "gap_id", "book_id", "origin", "state", "reason", "shortlist", "questions",
            "cycle_id", "ingest_job_id", "followup_job_id", "error", "preexisting")

# A pending attempt is live while its ingest has not failed nor been cancelled:
# an ingest cancelled by hand must not hold a slot forever, and one that
# completed still holds it until its followup records the book (the daily
# limit and the gap would otherwise not see it in between).
_LIVE = """
    FROM growth_attempt a JOIN job j ON j.id = a.ingest_job_id
   WHERE a.state = 'pending' AND j.state NOT IN ('failed', 'cancelled')"""


def _candidate(d: dict) -> Candidate:
    return Candidate(book_id=d["book_id"], title=d["title"], authors=tuple(d["authors"]),
                     subjects=tuple(d["subjects"]), languages=tuple(d["languages"]),
                     summary=d["summary"], download_count=d["download_count"],
                     terms=d.get("terms", 0))


def _attempt(row) -> Attempt:
    return Attempt(id=row[0], gap_id=row[1], book_id=row[2], origin=row[3], state=row[4],
                   reason=row[5], shortlist=tuple(_candidate(d) for d in row[6]),
                   questions=tuple(row[7]), cycle_id=row[8], ingest_job_id=row[9],
                   followup_job_id=row[10], error=row[11], preexisting=row[12])


class GrowthBookRepository:
    def start_attempt(self, a: Attempt) -> int:
        with connect() as connection:
            return connection.execute(
                "INSERT INTO growth_attempt (gap_id, book_id, origin, state, reason, shortlist,"
                " questions, cycle_id, preexisting)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (a.gap_id, a.book_id, a.origin, a.state, a.reason,
                 Jsonb([asdict(c) for c in a.shortlist]), Jsonb(list(a.questions)),
                 a.cycle_id, a.preexisting)).fetchone()[0]

    def attach_jobs(self, attempt_id: int, ingest_job_id: str = "",
                    followup_job_id: str = "") -> None:
        """An empty id leaves that column as it was."""
        with connect() as connection:
            connection.execute(
                "UPDATE growth_attempt"
                " SET ingest_job_id = COALESCE(NULLIF(%s, ''), ingest_job_id),"
                " followup_job_id = COALESCE(NULLIF(%s, ''), followup_job_id) WHERE id = %s",
                (ingest_job_id, followup_job_id, attempt_id))

    def finish_attempt(self, attempt_id: int, state: str, error: str = "") -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE growth_attempt SET state = %s, error = %s, finished_at = now()"
                " WHERE id = %s", (state, error, attempt_id))

    def check_attempt(self, attempt_id: int, outcome: str, served: int, total: int) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE growth_attempt SET outcome = %s, served = %s, total = %s,"
                " checked = (%s <> 'deferred') WHERE id = %s",
                (outcome, served, total, outcome, attempt_id))

    def attempt(self, attempt_id: int) -> Attempt | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {', '.join(_COLUMNS)} FROM growth_attempt WHERE id = %s",
                (attempt_id,)).fetchone()
        return _attempt(row) if row else None

    def unchecked(self) -> list[Attempt]:
        columns = ", ".join(f"a.{c}" for c in _COLUMNS)
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {columns} FROM growth_attempt a JOIN gap g ON g.id = a.gap_id"
                " WHERE a.state = 'completed' AND NOT a.checked AND g.state <> 'closed'"
                " ORDER BY a.created_at, a.id").fetchall()
        return [_attempt(r) for r in rows]

    def has_pending(self, gap_id: int) -> bool:
        with connect() as connection:
            return connection.execute(
                "SELECT EXISTS (SELECT 1" + _LIVE + " AND a.gap_id = %s)",
                (gap_id,)).fetchone()[0]

    def tried_for_gap(self, gap_id: int) -> set[int]:
        """Every book attempted for the gap, except a transient `error`: an
        outage says nothing about the book, so it is offered again."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id FROM growth_attempt WHERE gap_id = %s AND book_id IS NOT NULL"
                " AND state <> 'error'", (gap_id,)).fetchall()
        return {r[0] for r in rows}

    def failed_books(self) -> set[int]:
        """The books whose ingest failed because of the book (`failed`, never `error`)."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id FROM growth_attempt"
                " WHERE state = 'failed' AND book_id IS NOT NULL").fetchall()
        return {r[0] for r in rows}

    def pending_books(self) -> set[int]:
        """The books of live attempts, any origin: none is a candidate again."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT a.book_id" + _LIVE + " AND a.book_id IS NOT NULL").fetchall()
        return {r[0] for r in rows}

    def pending_counted(self) -> int:
        with connect() as connection:
            return connection.execute(
                "SELECT count(*)" + _LIVE + " AND a.origin <> 'user'").fetchone()[0]

    def counted_on(self, day: date) -> int:
        with connect() as connection:
            return connection.execute(
                "SELECT count(*) FROM growth_book WHERE origin <> 'user' AND completed_day = %s",
                (day,)).fetchone()[0]

    def record_book(self, book_id: int, origin: str, gap_id: int | None,
                    attempt_id: int | None, completed_day: date, mind_phase: str) -> None:
        with connect() as connection:
            connection.execute(
                "INSERT INTO growth_book (book_id, origin, gap_id, attempt_id, completed_day,"
                " mind_phase) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (book_id) DO NOTHING",
                (book_id, origin, gap_id, attempt_id, completed_day, mind_phase))

    def mind_pending(self) -> list[tuple[int, str]]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id, mind_phase FROM growth_book WHERE mind_phase <> 'projected'"
                " ORDER BY created_at, book_id").fetchall()
        return [(r[0], r[1]) for r in rows]

    def set_mind_phase(self, book_id: int, phase: str) -> None:
        with connect() as connection:
            connection.execute("UPDATE growth_book SET mind_phase = %s WHERE book_id = %s",
                               (phase, book_id))
