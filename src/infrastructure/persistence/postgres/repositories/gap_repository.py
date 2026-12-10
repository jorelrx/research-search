"""Gaps: clusters of bad searches. Implements `domain.growth.ports.GapStore`."""
from __future__ import annotations

from datetime import date

from psycopg.types.json import Jsonb

from domain.growth.gaps import GapCentroid, GapQuestion, GapSummary, gap_priority
from domain.growth.records import Hit, SearchRecord
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = ("id, state, label, size, created_at, updated_at, origin, diagnosis, "
            "book_attempts, evidence, tune_attempts")
_KEYS = ("id", "state", "label", "size", "created_at", "updated_at", "origin", "diagnosis",
         "book_attempts", "evidence", "tune_attempts")

# A reopened gap starts over: a user's gap goes straight back to the book
# queue (diagnosed `missing` now, as at its creation), any other is diagnosed
# again. The old diagnosis' evidence goes with it.
_REOPEN_SET = """
    state = CASE origin WHEN 'user' THEN 'diagnosed' ELSE 'open' END,
    diagnosis = CASE origin WHEN 'user' THEN 'missing' END,
    diagnosed_at = CASE origin WHEN 'user' THEN now() END,
    evidence = '{}', book_attempts = 0, tune_attempts = 0, rechecked_config = NULL,
    last_book_at = NULL, last_tune_at = NULL, tune_counted_config = NULL,
    tune_counted_day = NULL, closed_at = NULL, updated_at = now()"""

_SUMMARY = """
    SELECT g.id, g.origin, g.state, g.diagnosis, g.label, g.created_at, g.book_attempts,
      g.tune_attempts,
      (SELECT count(DISTINCT l.question_norm) FROM gap_question q
         JOIN search_log l ON l.id = q.search_id WHERE q.gap_id = g.id),
      EXISTS (SELECT 1 FROM gap_question q JOIN search_feedback f ON f.search_id = q.search_id
              WHERE q.gap_id = g.id),
      g.rechecked_config,
      g.last_tune_at IS NOT NULL AND (g.last_book_at IS NULL OR g.last_tune_at > g.last_book_at)
    FROM gap g WHERE {where}"""


def _summaries(where: str, params: tuple = ()) -> list[GapSummary]:
    with connect() as connection:
        rows = connection.execute(_SUMMARY.format(where=where), params).fetchall()
    summaries = [GapSummary(r[0], r[1], r[2], r[3], r[4], r[8], r[9], r[5], r[6], r[7],
                            r[10], r[11]) for r in rows]
    return sorted(summaries, key=gap_priority)


class GapRepository:
    def open_centroids(self) -> list[GapCentroid]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, centroid, size, state FROM gap"
                " WHERE state IN ('open', 'diagnosed', 'stuck') ORDER BY id").fetchall()
        return [GapCentroid(r[0], [float(x) for x in r[1]], r[2], r[3]) for r in rows]

    def create(self, search_id: int, label: str, centroid: list[float],
               origin: str = "demand", state: str = "open",
               diagnosis: str | None = None) -> int:
        with connect() as connection:
            gap_id = connection.execute(
                "INSERT INTO gap (label, centroid, size, origin, state, diagnosis, diagnosed_at) "
                "VALUES (%s, %s, 1, %s, %s, %s, CASE WHEN %s::text IS NULL THEN NULL "
                "ELSE now() END) RETURNING id",
                (label, centroid, origin, state, diagnosis, diagnosis)).fetchone()[0]
            connection.execute(
                "INSERT INTO gap_question (gap_id, search_id) VALUES (%s, %s)",
                (gap_id, search_id))
        return gap_id

    def attach(self, gap_id: int, search_id: int, centroid: list[float], size: int) -> bool:
        """True when the question reopened a `stuck` gap."""
        with connect() as connection:
            connection.execute(
                "INSERT INTO gap_question (gap_id, search_id) VALUES (%s, %s)",
                (gap_id, search_id))
            connection.execute(
                "UPDATE gap SET centroid = %s, size = %s, updated_at = now() WHERE id = %s",
                (centroid, size, gap_id))
            # A bad question landing on a stuck gap reopens it (same SQL as `reopen`).
            reopened = connection.execute(
                f"UPDATE gap SET {_REOPEN_SET} WHERE id = %s AND state = 'stuck'", (gap_id,))
            return reopened.rowcount > 0

    def reopen(self, gap_id: int) -> bool:
        with connect() as connection:
            row = connection.execute(
                f"UPDATE gap SET {_REOPEN_SET} WHERE id = %s AND state IN ('stuck', 'closed') "
                "RETURNING id", (gap_id,)).fetchone()
        return row is not None

    def to_diagnose(self) -> list[GapSummary]:
        return _summaries("g.state = 'open'")

    def queue(self) -> list[GapSummary]:
        return _summaries("g.state = 'diagnosed' AND g.diagnosis = 'missing'")

    def questions(self, gap_id: int) -> list[GapQuestion]:
        with connect() as connection:
            rows = connection.execute(
                """
                WITH members AS (
                  SELECT l.id, l.question, l.question_norm, l.params, l.took_ms, l.status,
                         l.origin, l.ts
                  FROM gap_question q JOIN search_log l ON l.id = q.search_id
                  WHERE q.gap_id = %s),
                newest AS (SELECT DISTINCT ON (question_norm) * FROM members
                           ORDER BY question_norm, id DESC)
                SELECT n.id, n.question, n.question_norm, n.params, n.took_ms, n.status,
                       n.origin, n.ts,
                  (SELECT f.verdict FROM search_feedback f
                   WHERE f.search_id IN (SELECT m.id FROM members m
                                         WHERE m.question_norm = n.question_norm)
                   ORDER BY f.id DESC LIMIT 1)
                FROM newest n""", (gap_id,)).fetchall()
            ids = [r[0] for r in rows]
            hits: dict[int, list[Hit]] = {i: [] for i in ids}
            if ids:
                for sid, rank, book_id, path, score, title in connection.execute(
                        "SELECT search_id, rank, book_id, path, score, book_title FROM search_hit "
                        "WHERE search_id = ANY(%s) ORDER BY search_id, rank", (ids,)).fetchall():
                    hits[sid].append(Hit(rank, book_id, path, score, title))
        out = [
            GapQuestion(SearchRecord(question=r[1], params=r[3] or {}, hits=hits[r[0]],
                                     took_ms=r[4], status=r[5], origin=r[6], id=r[0],
                                     question_norm=r[2], ts=r[7]), r[8])
            for r in rows
        ]
        out.sort(key=lambda q: (q.feedback is None, -q.record.ts.timestamp(), -q.record.id))
        return out

    def set_diagnosis(self, gap_id: int, diagnosis: str, evidence: dict) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE gap SET state = 'diagnosed', diagnosis = %s, evidence = %s, "
                "diagnosed_at = now(), updated_at = now() WHERE id = %s",
                (diagnosis, Jsonb(evidence), gap_id))

    def set_state(self, gap_id: int, state: str) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE gap SET state = %s, updated_at = now(), "
                "closed_at = CASE WHEN %s = 'closed' THEN now() ELSE closed_at END "
                "WHERE id = %s", (state, state, gap_id))

    def add_book_attempt(self, gap_id: int, attempt_id: int | None = None) -> int:
        """Given the attempt, the mark on it and the count move in one
        transaction: a followup run again before its attempt finished (a
        restart) does not count the book twice."""
        with connect() as connection:
            if attempt_id is not None:
                marked = connection.execute(
                    "UPDATE growth_attempt SET counted = true WHERE id = %s AND NOT counted",
                    (attempt_id,)).rowcount
                if not marked:
                    return connection.execute(
                        "SELECT book_attempts FROM gap WHERE id = %s", (gap_id,)).fetchone()[0]
            return connection.execute(
                "UPDATE gap SET book_attempts = book_attempts + 1, last_book_at = now(), "
                "updated_at = now() WHERE id = %s RETURNING book_attempts",
                (gap_id,)).fetchone()[0]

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
            attempts = connection.execute(
                "SELECT id, book_id, origin, state, reason, outcome, served, total, error, "
                "created_at FROM growth_attempt WHERE gap_id = %s ORDER BY id DESC",
                (gap_id,)).fetchall()
        out = dict(zip(_KEYS, row))
        out["questions"] = [
            {"search_id": q[0], "question": q[1], "origin": q[2], "ts": q[3],
             "feedback": q[4], "judgement": q[5]}
            for q in questions
        ]
        keys = ("id", "book_id", "origin", "state", "reason", "outcome", "served", "total",
                "error", "created_at")
        out["attempts"] = [dict(zip(keys, a)) for a in attempts]
        return out

    def tune_targets(self) -> list[GapSummary]:
        return _summaries(
            "g.state IN ('open', 'diagnosed') AND (g.diagnosis = 'misranked' "
            "OR (g.diagnosis = 'missing' AND g.book_attempts >= 1))")

    def measured(self, states: tuple[str, ...]) -> list[GapSummary]:
        return _summaries("g.state = ANY(%s)", (list(states),))

    def tune_attempts(self, gap_id: int) -> int:
        with connect() as connection:
            row = connection.execute(
                "SELECT tune_attempts FROM gap WHERE id = %s", (gap_id,)).fetchone()
        return row[0] if row else 0

    def add_tune_attempt(self, gap_ids: list[int], version: int, day: date) -> None:
        """Counts one tune run for each given gap, at most one per (version,
        day); `last_tune_at` moves on every run. The caller passes the run's
        targets only, never the whole measured set."""
        if not gap_ids:
            return
        with connect() as connection:
            connection.execute(
                """
                UPDATE gap SET
                  tune_attempts = tune_attempts + CASE
                    WHEN tune_counted_config = %(version)s AND tune_counted_day = %(day)s
                    THEN 0 ELSE 1 END,
                  tune_counted_config = %(version)s, tune_counted_day = %(day)s,
                  last_tune_at = now(), updated_at = now()
                WHERE id = ANY(%(ids)s)""",
                {"version": version, "day": day, "ids": list(gap_ids)})

    def set_rechecked(self, gap_id: int, version: int) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE gap SET rechecked_config = %s, updated_at = now() WHERE id = %s",
                (version, gap_id))

    def evidence(self, gap_id: int) -> dict:
        with connect() as connection:
            row = connection.execute(
                "SELECT evidence FROM gap WHERE id = %s", (gap_id,)).fetchone()
        return row[0] if row else {}

    def add_evidence(self, gap_id: int, patch: dict) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE gap SET evidence = evidence || %s, updated_at = now() WHERE id = %s",
                (Jsonb(patch), gap_id))
