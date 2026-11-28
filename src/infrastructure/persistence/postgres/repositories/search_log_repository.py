"""The search log: every search, the client's feedback, the judge's verdicts.

Implements `domain.growth.ports.SearchLog`. "Latest" feedback or judgement
means the highest id.
"""
from __future__ import annotations

from datetime import datetime

from psycopg.types.json import Jsonb

from domain.growth.gaps import normalise_question, search_is_bad
from domain.growth.records import (
    TRAFFIC_ORIGINS, Feedback, Hit, Judgement, SearchRecord, split_passage_key,
)
from infrastructure.persistence.postgres.connection import connect

# Logging is best-effort: never wait the pool's 30 s default on the /search path.
RECORD_TIMEOUT = 1.0
# `SET LOCAL`: it lasts only for the record's own transaction.
RECORD_STATEMENT_TIMEOUT = "SET LOCAL statement_timeout = '1s'"

_COLUMNS = ("l.id, l.ts, l.question, l.question_norm, l.params, l.took_ms, l.status, "
            "l.origin, l.config_version")

# Searches nobody has answered yet for this prompt version: HTTP 200, no client
# feedback, no judgement in the version, and the question never judged in it
# through any other search.
_JUDGEABLE = """
    l.status = 200
    AND NOT EXISTS (SELECT 1 FROM search_feedback f WHERE f.search_id = l.id)
    AND NOT EXISTS (SELECT 1 FROM search_judgement j
                    JOIN search_log o ON o.id = j.search_id
                    WHERE j.prompt_version = %(pv)s AND o.question_norm = l.question_norm)
"""

_PASSAGE_RANK = {"irrelevant": 0, "partial": 1, "relevant": 2}


def _hits_by_search(connection, ids: list[int]) -> dict[int, list[Hit]]:
    if not ids:
        return {}
    rows = connection.execute(
        "SELECT search_id, rank, book_id, path, score, book_title FROM search_hit "
        "WHERE search_id = ANY(%s) ORDER BY search_id, rank", (ids,)).fetchall()
    out: dict[int, list[Hit]] = {i: [] for i in ids}
    for sid, rank, book_id, path, score, title in rows:
        out[sid].append(Hit(rank, book_id, path, score, title))
    return out


def _records(connection, rows) -> list[SearchRecord]:
    hits = _hits_by_search(connection, [r[0] for r in rows])
    return [
        SearchRecord(question=r[2], params=r[4] or {}, hits=hits[r[0]], took_ms=r[5],
                     status=r[6], origin=r[7], id=r[0], question_norm=r[3], ts=r[1],
                     config_version=r[8])
        for r in rows
    ]


class SearchLogRepository:
    """Implements domain.growth.ports.SearchLog."""

    def record(self, r: SearchRecord) -> int:
        norm = r.question_norm or normalise_question(r.question)
        with connect(timeout=RECORD_TIMEOUT) as connection:
            # The acquire is bounded above; this bounds a statement that hangs.
            connection.execute(RECORD_STATEMENT_TIMEOUT)
            search_id = connection.execute(
                "INSERT INTO search_log (question, question_norm, params, took_ms, status, origin, "
                "config_version) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (r.question, norm, Jsonb(r.params), r.took_ms, r.status, r.origin,
                 r.config_version),
            ).fetchone()[0]
            if r.hits:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO search_hit (search_id, rank, book_id, path, score, book_title) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        [(search_id, h.rank, h.book_id, h.path, h.score, h.book_title)
                         for h in r.hits])
        return search_id

    def get(self, search_id: int) -> SearchRecord | None:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM search_log l WHERE l.id = %s", (search_id,)).fetchall()
            return _records(connection, rows)[0] if rows else None

    def add_feedback(self, f: Feedback) -> None:
        with connect() as connection:
            feedback_id = connection.execute(
                "INSERT INTO search_feedback (search_id, verdict, reason) "
                "VALUES (%s, %s, %s) RETURNING id",
                (f.search_id, f.verdict, f.reason)).fetchone()[0]
            passages = list(dict.fromkeys(f.passages))
            if passages:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO search_feedback_passage (feedback_id, book_id, path) "
                        "VALUES (%s, %s, %s)",
                        [(feedback_id, book_id, path) for book_id, path in passages])

    def add_judgement(self, j: Judgement) -> None:
        with connect() as connection:
            row = connection.execute(
                "INSERT INTO search_judgement (search_id, prompt_version, provider, model, verdict) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (search_id, prompt_version) DO NOTHING "
                "RETURNING id",
                (j.search_id, j.prompt_version, j.provider, j.model, j.verdict)).fetchone()
            if row is None:
                return
            if j.passages:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO search_judgement_passage "
                        "(judgement_id, book_id, path, verdict) VALUES (%s, %s, %s, %s)",
                        [(row[0], *split_passage_key(key), verdict)
                         for key, verdict in j.passages.items()])

    def to_judge(self, limit: int, prompt_version: str, since: datetime) -> list[SearchRecord]:
        sql = f"""
            SELECT * FROM (
              SELECT DISTINCT ON (l.question_norm) {_COLUMNS}
              FROM search_log l
              WHERE {_JUDGEABLE}
                AND (l.origin = 'backlog' OR (l.origin = 'api' AND l.ts >= %(since)s))
              ORDER BY l.question_norm, l.id DESC
            ) latest
            ORDER BY (origin = 'backlog') DESC,
                     CASE WHEN origin = 'backlog' THEN ts END ASC,
                     ts DESC, id DESC
            LIMIT %(limit)s"""
        with connect() as connection:
            rows = connection.execute(
                sql, {"pv": prompt_version, "since": since, "limit": limit}).fetchall()
            return _records(connection, rows)

    def bad_unassigned(self) -> list[SearchRecord]:
        """Bad searches in no gap yet. Only HTTP 200 (a 503 says the acervo was
        broken, not that it lacks the answer, so feedback on it never makes a
        gap) and only traffic origins: reruns, requests and invented questions
        are the loop's own searches."""
        sql = f"""
            SELECT {_COLUMNS},
              (SELECT f.verdict FROM search_feedback f WHERE f.search_id = l.id
               ORDER BY f.id DESC LIMIT 1),
              (SELECT j.verdict FROM search_judgement j WHERE j.search_id = l.id
               ORDER BY j.id DESC LIMIT 1)
            FROM search_log l
            WHERE l.status = 200
              AND l.origin = ANY(%s)
              AND NOT EXISTS (SELECT 1 FROM gap_question g WHERE g.search_id = l.id)
            ORDER BY l.ts ASC, l.id ASC"""
        with connect() as connection:
            rows = [r for r in connection.execute(sql, (list(TRAFFIC_ORIGINS),)).fetchall()
                    if search_is_bad(r[9], r[10])]
            return _records(connection, [r[:9] for r in rows])

    def has_question(self, question_norm: str, origin: str) -> bool:
        """Answered (HTTP 200) searches only: a question searched during an
        outage is not known yet."""
        with connect() as connection:
            return connection.execute(
                "SELECT 1 FROM search_log WHERE question_norm = %s AND origin = %s "
                "AND status = 200 LIMIT 1",
                (question_norm, origin)).fetchone() is not None

    def has_backlog(self) -> bool:
        """Any `backlog` search at all: the one-time import already ran."""
        with connect() as connection:
            return connection.execute(
                "SELECT 1 FROM search_log WHERE origin = 'backlog' LIMIT 1").fetchone() is not None

    def passage_verdicts(self, norms: list[str]) -> dict[str, dict[tuple[int, str], str]]:
        """Per normalised question, a verdict per (book_id, path), over every
        search of the question and every prompt version: the judge's passage
        verdicts, plus `client` for passages named in `useful`/`partial`
        feedback. Precedence client > relevant > partial > irrelevant."""
        if not norms:
            return {}
        with connect() as connection:
            judged = connection.execute(
                "SELECT l.question_norm, p.book_id, p.path, p.verdict "
                "FROM search_judgement_passage p "
                "JOIN search_judgement j ON j.id = p.judgement_id "
                "JOIN search_log l ON l.id = j.search_id "
                "WHERE l.question_norm = ANY(%s)", (norms,)).fetchall()
            marked = connection.execute(
                "SELECT l.question_norm, p.book_id, p.path "
                "FROM search_feedback_passage p "
                "JOIN search_feedback f ON f.id = p.feedback_id "
                "JOIN search_log l ON l.id = f.search_id "
                "WHERE l.question_norm = ANY(%s) AND f.verdict IN ('useful', 'partial')",
                (norms,)).fetchall()
        out: dict[str, dict[tuple[int, str], str]] = {}
        for norm, book_id, path, verdict in judged:
            seen = out.setdefault(norm, {})
            key = (book_id, path)
            if _PASSAGE_RANK[verdict] > _PASSAGE_RANK.get(seen.get(key), -1):
                seen[key] = verdict
        for norm, book_id, path in marked:
            out.setdefault(norm, {})[(book_id, path)] = "client"
        return out

    def served_questions(self, limit: int) -> list[tuple[str, str]]:
        """`(question, norm)` of the newest search of each question that traffic
        served: the latest feedback is `useful`, or there is none and the latest
        judgement is `served`. Newest first."""
        sql = """
            SELECT question, question_norm FROM (
              SELECT DISTINCT ON (l.question_norm) l.question, l.question_norm, l.id
              FROM search_log l
              WHERE l.status = 200 AND l.origin = ANY(%s)
                AND CASE
                  WHEN EXISTS (SELECT 1 FROM search_feedback f WHERE f.search_id = l.id)
                    THEN (SELECT f.verdict FROM search_feedback f WHERE f.search_id = l.id
                          ORDER BY f.id DESC LIMIT 1) = 'useful'
                  ELSE COALESCE((SELECT j.verdict FROM search_judgement j
                                 WHERE j.search_id = l.id ORDER BY j.id DESC LIMIT 1),
                                '') = 'served'
                END
              ORDER BY l.question_norm, l.id DESC
            ) newest ORDER BY id DESC LIMIT %s"""
        with connect() as connection:
            rows = connection.execute(sql, (list(TRAFFIC_ORIGINS), limit)).fetchall()
        return [(r[0], r[1]) for r in rows]
