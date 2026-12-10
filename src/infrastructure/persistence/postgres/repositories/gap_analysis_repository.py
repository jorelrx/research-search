"""The daily gap analysis. Implements `domain.growth.ports.GapAnalysisStore`.

`gap_analysis` has one row per analysis of a gap, `gap_analysis_path` one per
(analysis, question, path). No foreign key to `gap`: the analysis outlives the
gap, like the diary. A row's rank is `rank` (NULL: no relevant passage) plus
`unknown` (no relevant passage found, some still unjudged); read back, `rank`
is `int | None | "unknown"` again.
"""
from __future__ import annotations

from datetime import datetime

from psycopg.types.json import Jsonb

from domain.growth.analysis import UNKNOWN
from infrastructure.persistence.postgres.connection import connect

_ANALYSIS = ("id", "job_id", "gap_id", "stage", "fingerprint", "config_version", "books",
             "summary", "created_at")
_ROW = ("analysis_id", "question", "question_norm", "path", "rank", "unknown",
        "unavailable", "deep_rank", "empty", "took_ms", "top", "causes")


def _rank(rank, unknown: bool):
    return UNKNOWN if unknown else rank


def _with_rows(connection, analyses: list[dict]) -> list[dict]:
    ids = [a["id"] for a in analyses]
    by_id: dict[int, list[dict]] = {i: [] for i in ids}
    if ids:
        rows = connection.execute(
            f"SELECT {', '.join(_ROW)} FROM gap_analysis_path"
            " WHERE analysis_id = ANY(%s) ORDER BY analysis_id, question_norm, path",
            (ids,)).fetchall()
        for r in rows:
            row = dict(zip(_ROW, r))
            row["rank"] = _rank(row["rank"], row["unknown"])
            by_id[row.pop("analysis_id")].append(row)
    for a in analyses:
        a["rows"] = by_id[a["id"]]
    return analyses


class GapAnalysisRepository:
    def last(self, gap_id: int) -> tuple[str, datetime] | None:
        with connect() as connection:
            row = connection.execute(
                "SELECT fingerprint, created_at FROM gap_analysis WHERE gap_id = %s"
                " ORDER BY id DESC LIMIT 1", (gap_id,)).fetchone()
        return (row[0], row[1]) if row else None

    def save(self, job_id: str, gap_id: int, stage: str, fingerprint: str,
             config_version: int | None, books: list, summary: dict,
             rows: list[dict]) -> int:
        with connect() as connection:
            analysis_id = connection.execute(
                "INSERT INTO gap_analysis (job_id, gap_id, stage, fingerprint, config_version,"
                " books, summary) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (job_id, gap_id, stage, fingerprint, config_version, Jsonb(books),
                 Jsonb(summary))).fetchone()[0]
            if rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO gap_analysis_path (analysis_id, question, question_norm,"
                        " path, rank, unknown, unavailable, deep_rank, empty, took_ms, top,"
                        " causes) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        [(analysis_id, r["question"], r["question_norm"], r["path"],
                          None if r.get("rank") == UNKNOWN else r.get("rank"),
                          r.get("rank") == UNKNOWN, bool(r.get("unavailable")),
                          r.get("deep_rank"),
                          bool(r.get("empty")), int(r.get("took_ms") or 0),
                          Jsonb(r.get("top") or []), Jsonb(r.get("causes") or []))
                         for r in rows])
        return analysis_id

    def latest(self, gap_ids: list[int] | None = None) -> list[dict]:
        where, params = ("WHERE gap_id = ANY(%s)", (list(gap_ids),)) if gap_ids is not None \
            else ("", ())
        with connect() as connection:
            found = connection.execute(
                f"SELECT DISTINCT ON (gap_id, stage) {', '.join(_ANALYSIS)} FROM gap_analysis"
                f" {where} ORDER BY gap_id, stage, id DESC", params).fetchall()
            analyses = sorted((dict(zip(_ANALYSIS, r)) for r in found), key=lambda a: a["id"])
            return _with_rows(connection, analyses)

    def for_gap(self, gap_id: int, limit: int = 20) -> list[dict]:
        with connect() as connection:
            found = connection.execute(
                f"SELECT {', '.join(_ANALYSIS)} FROM gap_analysis WHERE gap_id = %s"
                " ORDER BY id DESC LIMIT %s", (gap_id, limit)).fetchall()
            return _with_rows(connection, [dict(zip(_ANALYSIS, r)) for r in found])

    def for_book(self, book_id: int) -> list[dict]:
        with connect() as connection:
            found = connection.execute(
                "SELECT id, gap_id, stage, created_at FROM gap_analysis"
                " WHERE books @> jsonb_build_array(jsonb_build_array(%s::int))"
                " ORDER BY id", (book_id,)).fetchall()
        return [{"id": r[0], "gap_id": r[1], "stage": r[2], "created_at": r[3]}
                for r in found]
