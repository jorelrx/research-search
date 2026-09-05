"""What the agent remembers between episodes.

Six tables, SQLite, written only through the agent's own tools. `decision` is
the one that exists for the reader rather than the agent: without a row per
tool call, a loop that ran for two days leaves nothing legible behind.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS question (
    id         INTEGER PRIMARY KEY,
    text       TEXT NOT NULL,
    language   TEXT NOT NULL,
    kind       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS probe (
    id          INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES question(id),
    at          TEXT NOT NULL,
    top1_book   INTEGER,
    top1_path   TEXT,
    verdict     TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS book (
    id              INTEGER PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT '',
    discovered_by   TEXT NOT NULL DEFAULT '',
    parsed_coverage REAL,
    ingested_at     TEXT,
    verdict         TEXT NOT NULL DEFAULT '',
    removed_at      TEXT,
    preexisting     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS allowlist (
    book_id       INTEGER PRIMARY KEY,
    query         TEXT NOT NULL,
    discovered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision (
    id             INTEGER PRIMARY KEY,
    episode_id     INTEGER NOT NULL,
    at             TEXT NOT NULL,
    tool           TEXT NOT NULL,
    args_json      TEXT NOT NULL,
    result_summary TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS episode (
    id             INTEGER PRIMARY KEY,
    started_at     TEXT NOT NULL,
    ended_at       TEXT,
    cycles         INTEGER NOT NULL DEFAULT 0,
    closing_note   TEXT NOT NULL DEFAULT '',
    pending_job    TEXT NOT NULL DEFAULT ''
);
"""


@dataclass(frozen=True)
class Question:
    id: int
    text: str
    language: str
    kind: str
    last_verdict: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class State:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def _write(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        cursor = self.db.execute(sql, params)
        self.db.commit()
        return cursor

    # -- curriculum --------------------------------------------------------

    def add_question(self, text: str, language: str, kind: str) -> int:
        cursor = self._write(
            "INSERT INTO question (text, language, kind, created_at) "
            "VALUES (?, ?, ?, ?)", (text, language, kind, _now()))
        return int(cursor.lastrowid)

    def record_probe(self, question_id: int, top1_book: int | None,
                     top1_path: str | None, verdict: str, note: str) -> None:
        self._write(
            "INSERT INTO probe (question_id, at, top1_book, top1_path, verdict, note) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (question_id, _now(), top1_book, top1_path, verdict, note))

    def find_question(self, text: str) -> int | None:
        """The id of a question already asked verbatim, open or answered.

        Exists so `toolbox` never reaches into `self.db` for its own SQL:
        recording a second verdict on the same question must update that
        question, not add a duplicate to the curriculum.
        """
        row = self.db.execute(
            "SELECT id FROM question WHERE text = ? ORDER BY id LIMIT 1",
            (text,)).fetchone()
        return int(row["id"]) if row else None

    def open_questions(self, limit: int = 10) -> list[Question]:
        """Oldest first, and only those never probed to `answered`.

        The verdict shown is the latest one, so a question probed `empty` and
        then `weak` reads as `weak` — the agent should see where it got to,
        not where it started.
        """
        rows = self.db.execute(
            "SELECT q.id, q.text, q.language, q.kind, "
            "       COALESCE((SELECT p.verdict FROM probe p "
            "                 WHERE p.question_id = q.id "
            "                 ORDER BY p.id DESC LIMIT 1), '') AS last_verdict "
            "FROM question q "
            "WHERE NOT EXISTS (SELECT 1 FROM probe p "
            "                  WHERE p.question_id = q.id AND p.verdict = 'answered') "
            "ORDER BY q.id ASC LIMIT ?", (limit,)).fetchall()
        return [Question(row["id"], row["text"], row["language"], row["kind"],
                         row["last_verdict"]) for row in rows]

    def counts(self) -> dict[str, int]:
        one = lambda sql: int(self.db.execute(sql).fetchone()[0])  # noqa: E731
        questions = one("SELECT COUNT(*) FROM question")
        answered = one("SELECT COUNT(DISTINCT question_id) FROM probe "
                       "WHERE verdict = 'answered'")
        return {
            "questions": questions,
            "answered": answered,
            "open": questions - answered,
            "books_ingested": one("SELECT COUNT(*) FROM book "
                                  "WHERE ingested_at IS NOT NULL "
                                  "AND removed_at IS NULL"),
            "books_removed": one("SELECT COUNT(*) FROM book "
                                 "WHERE removed_at IS NOT NULL"),
        }

    def language_coverage(self) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT language, COUNT(*) AS n FROM question "
            "GROUP BY language ORDER BY n DESC, language ASC").fetchall()
        return {row["language"]: int(row["n"]) for row in rows}

    # -- books -------------------------------------------------------------

    def allow(self, book_id: int, query: str) -> None:
        self._write(
            "INSERT OR REPLACE INTO allowlist (book_id, query, discovered_at) "
            "VALUES (?, ?, ?)", (book_id, query, _now()))

    def is_allowed(self, book_id: int) -> bool:
        return self.db.execute(
            "SELECT 1 FROM allowlist WHERE book_id = ?",
            (book_id,)).fetchone() is not None

    def note_book(self, book_id: int, title: str, discovered_by: str,
                  parsed_coverage: float | None = None) -> None:
        """Upsert that only ever fills blanks in.

        Callers reach this from three directions — `discover` knows the title
        and the query, `parse_book` knows the coverage, `mark_ingested` knows
        neither — so an empty argument means "I don't know", never "erase it".
        """
        self._write(
            "INSERT INTO book (id, title, discovered_by, parsed_coverage) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "  title = CASE WHEN excluded.title <> '' "
            "               THEN excluded.title ELSE book.title END, "
            "  discovered_by = CASE WHEN excluded.discovered_by <> '' "
            "                       THEN excluded.discovered_by "
            "                       ELSE book.discovered_by END, "
            "  parsed_coverage = COALESCE(excluded.parsed_coverage, "
            "                             book.parsed_coverage)",
            (book_id, title, discovered_by, parsed_coverage))

    def mark_ingested(self, book_id: int) -> None:
        self.note_book(book_id, "", "")
        self._write("UPDATE book SET ingested_at = ?, removed_at = NULL "
                    "WHERE id = ?", (_now(), book_id))

    def mark_preexisting(self, book_id: int) -> None:
        """Record that the acervo already had this book before the agent
        touched it — learned from `discover`'s own `ingested` flag on the
        candidate, never inferred locally.

        Skipped when the book is already agent-ingested. `/discover` reports
        `ingested: true` for any book currently in the acervo, including one
        the agent itself brought in during an earlier episode — re-running
        the same discover query is ordinary operation, not a new sighting of
        someone else's book. Without this guard that re-run would flip
        `preexisting` on the agent's own book and permanently strip its
        ability to reindex or remove work it did itself. The check is
        against current ownership, not history, so it only ever protects a
        book the agent still owns; a book it once owned and has since
        removed is not exempted.

        Read by `agent_ingested`, so calling `ingest` on a book that truly
        already existed (a successful no-op against the API) never confers
        removal provenance: `delete_book` stays refused for a human's book
        even after the agent "ingests" it.
        """
        if self.agent_ingested(book_id):
            return
        self.note_book(book_id, "", "")
        self._write("UPDATE book SET preexisting = 1 WHERE id = ?", (book_id,))

    def mark_removed(self, book_id: int) -> None:
        self._write("UPDATE book SET removed_at = ? WHERE id = ?",
                    (_now(), book_id))

    def agent_ingested(self, book_id: int) -> bool:
        """True only for a book the agent itself brought in: ingested, not
        since removed, and not flagged `preexisting` — a book the acervo
        already had before the agent called `ingest` on it.
        """
        return self.db.execute(
            "SELECT 1 FROM book WHERE id = ? AND ingested_at IS NOT NULL "
            "AND removed_at IS NULL AND preexisting = 0",
            (book_id,)).fetchone() is not None

    def already_in_acervo(self, book_id: int) -> bool:
        """True when the acervo holds this book right now, however it got there.

        Deliberately wider than `agent_ingested`, which answers a question
        about *provenance* (may the agent reindex or remove this?). Here the
        question is about *presence*, and the two flags that carry it are
        disjoint: `mark_ingested` sets `ingested_at` and leaves `preexisting`
        at 0, `mark_preexisting` sets `preexisting` and never sets
        `ingested_at`. Checking either column alone misses half the books.
        """
        return self.db.execute(
            "SELECT 1 FROM book WHERE id = ? AND ("
            "  preexisting = 1"
            "  OR (ingested_at IS NOT NULL AND removed_at IS NULL))",
            (book_id,)).fetchone() is not None

    def books(self) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM book ORDER BY id").fetchall()]

    # -- audit -------------------------------------------------------------

    def log_decision(self, episode_id: int, tool: str, args: dict,
                     result_summary: str) -> None:
        self._write(
            "INSERT INTO decision (episode_id, at, tool, args_json, result_summary) "
            "VALUES (?, ?, ?, ?, ?)",
            (episode_id, _now(), tool, json.dumps(args, ensure_ascii=False),
             result_summary))

    def recent_decisions(self, limit: int = 10) -> list[str]:
        rows = self.db.execute(
            "SELECT tool, args_json, result_summary FROM decision "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [f"{row['tool']}({row['args_json']}) -> {row['result_summary']}"
                for row in rows]

    def decision_counts(self) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT tool, COUNT(*) AS n FROM decision "
            "GROUP BY tool ORDER BY n DESC, tool ASC").fetchall()
        return {row["tool"]: int(row["n"]) for row in rows}

    # -- episodes ----------------------------------------------------------

    def start_episode(self) -> int:
        cursor = self._write(
            "INSERT INTO episode (started_at) VALUES (?)", (_now(),))
        return int(cursor.lastrowid)

    def close_episode(self, episode_id: int, cycles: int,
                      closing_note: str) -> None:
        self._write("UPDATE episode SET ended_at = ?, cycles = ?, "
                    "closing_note = ? WHERE id = ?",
                    (_now(), cycles, closing_note, episode_id))

    def last_closing_note(self) -> str:
        row = self.db.execute(
            "SELECT closing_note FROM episode WHERE ended_at IS NOT NULL "
            "ORDER BY id DESC LIMIT 1").fetchone()
        return row["closing_note"] if row else ""

    def set_pending_job(self, episode_id: int, job_id: str) -> None:
        self._write("UPDATE episode SET pending_job = ? WHERE id = ?",
                    (job_id, episode_id))

    def clear_pending_job(self, job_id: str) -> None:
        """Forget a job that reached a terminal state.

        `set_pending_job` had no counterpart, so the column only ever moved
        away from empty: one ingest id stayed "pending" for the rest of the
        run. Cleared by job id, not by episode, because the job that resolves
        may well have been started by an earlier one.
        """
        self._write("UPDATE episode SET pending_job = '' WHERE pending_job = ?",
                    (job_id,))

    def pending_job(self) -> str:
        row = self.db.execute(
            "SELECT pending_job FROM episode WHERE pending_job <> '' "
            "ORDER BY id DESC LIMIT 1").fetchone()
        return row["pending_job"] if row else ""
