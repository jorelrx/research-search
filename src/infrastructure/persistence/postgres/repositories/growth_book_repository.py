"""Attempts to bring a book in, and the books growth brought.
Implements `domain.growth.ports.GrowthBooks`."""
from __future__ import annotations

from dataclasses import asdict
from datetime import date

from psycopg.types.json import Jsonb

from domain.growth.books import Attempt, Candidate, failed_books_of
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = ("id", "gap_id", "book_id", "origin", "state", "reason", "shortlist", "questions",
            "cycle_id", "ingest_job_id", "followup_job_id", "error", "preexisting",
            "sweeps", "deferrals")

# Whether one of the attempt's two jobs (the ingest, or the latest followup
# `attach_jobs` points at) is still queued or running.
_RUNS = """EXISTS (SELECT 1 FROM job j WHERE j.id IN (a.ingest_job_id, a.followup_job_id)
                   AND j.state IN ('queued', 'running'))"""

# A pending attempt is live while its ingest or its followup is still to run:
# a completed ingest holds its slot until its followup records the book (the
# daily limit and the gap would otherwise not see it in between), and an
# attempt whose followup was cancelled by hand or failed holds none — it is an
# orphan, which the cycle's step 0 sweeps.
_LIVE = f"""
    FROM growth_attempt a
   WHERE a.state = 'pending' AND {_RUNS}"""


def _candidate(d: dict) -> Candidate:
    return Candidate(book_id=d["book_id"], title=d["title"], authors=tuple(d["authors"]),
                     subjects=tuple(d["subjects"]), languages=tuple(d["languages"]),
                     summary=d["summary"], download_count=d["download_count"],
                     terms=d.get("terms", 0))


def _attempt(row) -> Attempt:
    return Attempt(id=row[0], gap_id=row[1], book_id=row[2], origin=row[3], state=row[4],
                   reason=row[5], shortlist=tuple(_candidate(d) for d in row[6]),
                   questions=tuple(row[7]), cycle_id=row[8], ingest_job_id=row[9],
                   followup_job_id=row[10], error=row[11], preexisting=row[12],
                   sweeps=row[13], deferrals=row[14])


def _books(rows) -> list[dict]:
    """`book_id, origin, gap_id, attempt_id, attempt_state, mind_phase` rows as dicts."""
    return [{"book_id": r[0], "origin": r[1], "gap_id": r[2], "attempt_id": r[3],
             "attempt_state": r[4], "mind_phase": r[5]} for r in rows]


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

    def check_attempt(self, attempt_id: int, outcome: str, served: int, total: int,
                      count_deferral: bool = True) -> None:
        counts = outcome == "deferred" and count_deferral
        with connect() as connection:
            connection.execute(
                "UPDATE growth_attempt SET outcome = %s, served = %s, total = %s,"
                " checked = (%s <> 'deferred'), deferrals = deferrals + %s WHERE id = %s",
                (outcome, served, total, outcome, int(counts), attempt_id))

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

    def orphans(self) -> list[Attempt]:
        """Both job ids are attached in one write after both enqueues, so an
        attempt still being launched (from the API's thread) is never one."""
        columns = ", ".join(f"a.{c}" for c in _COLUMNS)
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {columns} FROM growth_attempt a"
                " WHERE a.state = 'pending' AND a.ingest_job_id <> ''"
                f" AND a.followup_job_id <> '' AND NOT {_RUNS}"
                " ORDER BY a.created_at, a.id").fetchall()
        return [_attempt(r) for r in rows]

    def add_sweep(self, attempt_id: int) -> None:
        with connect() as connection:
            connection.execute("UPDATE growth_attempt SET sweeps = sweeps + 1 WHERE id = %s",
                               (attempt_id,))

    def tried_for_gap(self, gap_id: int) -> set[int]:
        """Every book attempted for the gap, except a transient `error`: an
        outage says nothing about the book, so it is offered again."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id FROM growth_attempt WHERE gap_id = %s AND book_id IS NOT NULL"
                " AND state <> 'error'", (gap_id,)).fetchall()
        return {r[0] for r in rows}

    def failed_books(self) -> set[int]:
        """The books whose ingest failed because of the book (`failed`), or
        failed transiently on three local days (`failed_books_of`)."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id, state, error, finished_at FROM growth_attempt"
                " WHERE state IN ('failed', 'error') AND book_id IS NOT NULL").fetchall()
        # The day is the process's local one, like `completed_day`.
        return failed_books_of((r[0], r[1], r[2], r[3].astimezone().date() if r[3] else None)
                               for r in rows)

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
                    attempt_id: int | None, completed_day: date | None, mind_phase: str,
                    inherited_from: str = "") -> None:
        """An inherited book has no `completed_day`: it never counts against a day."""
        with connect() as connection:
            connection.execute(
                "INSERT INTO growth_book (book_id, origin, gap_id, attempt_id, completed_day,"
                " mind_phase, inherited_from) VALUES (%s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (book_id) DO NOTHING",
                (book_id, origin, gap_id, attempt_id, completed_day, mind_phase,
                 inherited_from))

    def of_cycle(self, cycle_id: str) -> list[dict]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT a.book_id, coalesce(b.origin, a.origin), a.gap_id, a.id, a.state,"
                " b.mind_phase FROM growth_attempt a"
                " LEFT JOIN growth_book b ON b.attempt_id = a.id"
                " WHERE a.cycle_id = %s AND a.book_id IS NOT NULL ORDER BY a.id",
                (cycle_id,)).fetchall()
        return _books(rows)

    def inherited(self, version: str) -> list[dict]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id, origin, gap_id, attempt_id, NULL, mind_phase"
                " FROM growth_book WHERE inherited_from = %s ORDER BY book_id",
                (version,)).fetchall()
        return _books(rows)

    def coverage_refusals(self) -> list[Attempt]:
        """Attempts whose ingest the coverage gate refused ("coverage 61.5% below 90%. ...")."""
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {', '.join(_COLUMNS)} FROM growth_attempt"
                " WHERE state = 'failed' AND error LIKE 'coverage %' ORDER BY id").fetchall()
        return [_attempt(r) for r in rows]

    def mind_pending(self) -> list[tuple[int, str]]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_id, mind_phase FROM growth_book WHERE mind_phase <> 'projected'"
                " ORDER BY created_at, book_id").fetchall()
        return [(r[0], r[1]) for r in rows]

    def incomplete_books(self) -> list[int]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT g.book_id FROM growth_book g"
                " LEFT JOIN ingestion i ON i.book_id = g.book_id"
                " WHERE i.book_id IS NULL OR i.stage <> 'completed' OR i.status <> 'ok'"
                " ORDER BY g.book_id").fetchall()
        return [r[0] for r in rows]

    def set_mind_phase(self, book_id: int, phase: str) -> None:
        with connect() as connection:
            connection.execute("UPDATE growth_book SET mind_phase = %s WHERE book_id = %s",
                               (phase, book_id))
