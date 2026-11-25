"""Persistence for relations between claims of different authors.

`claim_relation` references `claim(id) ON DELETE CASCADE`: a reannotation
deletes the old claims and their relations with them. `relation_pair` keeps
the resume state per fragment pair, keyed by the claims fingerprint, so the
pair is judged again once its claims change.
"""
from __future__ import annotations

from domain.relations.drafts import (
    RELATABLE_STANCES, ClaimRef, PairInput, RelationDraft, Side, split_pair_key,
)
from infrastructure.persistence.postgres.connection import connect

_RUN_KEYS = ("id", "provider", "model", "prompt_version", "status", "started_at",
             "finished_at", "pairs_total", "pairs_done", "pairs_failed",
             "relations_kept", "relations_rejected", "error")


class RelationRepository:
    """Implements `domain.relations.ports.RelationStore`."""

    def sides(self, book_id: int, path: str) -> Side | None:
        with connect() as connection:
            fragment = connection.execute(
                "SELECT text, breadcrumb, authors FROM fragment"
                " WHERE book_id = %s AND path = %s", (book_id, path)).fetchone()
            if fragment is None:
                return None
            rows = connection.execute(
                """
                SELECT cl.id, cl.text_pt, cl.stance, cl.speaker, cl.speaker_name,
                       cl.quote,
                       coalesce(array_agg(c.id ORDER BY c.id)
                                FILTER (WHERE c.id IS NOT NULL), '{}'),
                       coalesce(array_agg(c.label_en ORDER BY c.id)
                                FILTER (WHERE c.id IS NOT NULL), '{}')
                  FROM claim cl
                  LEFT JOIN claim_concept cc ON cc.claim_id = cl.id
                  LEFT JOIN concept c ON c.id = cc.concept_id
                 WHERE cl.book_id = %s AND cl.path = %s
                   AND cl.stance = ANY(%s)
                 GROUP BY cl.id ORDER BY cl.id
                """, (book_id, path, list(RELATABLE_STANCES))).fetchall()
        text, breadcrumb, authors = fragment
        claims = tuple(
            ClaimRef(id=cid, book_id=book_id, path=path, text_pt=text_pt,
                     stance=stance, speaker=speaker, speaker_name=name or "",
                     quote=quote, concept_ids=frozenset(ids),
                     concept_labels=tuple(zip(ids, labels)))
            for cid, text_pt, stance, speaker, name, quote, ids, labels in rows)
        return Side(book_id=book_id, path=path, text=text,
                    breadcrumb=breadcrumb or "", authors=tuple(authors or ()),
                    claims=claims)

    def authors_overlap(self, a_book: int, b_book: int) -> bool:
        """True when the two books share an author (translators and editors
        do not count: a shared translator is no reason to skip a debate)."""
        with connect() as connection:
            return connection.execute(
                """
                SELECT EXISTS (
                  SELECT 1 FROM book_author x
                    JOIN book_author y ON y.slug = x.slug
                   WHERE x.book_id = %s AND y.book_id = %s
                     AND x.contribution = 'author' AND y.contribution = 'author')
                """, (a_book, b_book)).fetchone()[0]

    def done(self, prompt_version: str) -> dict[str, str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT book_a, path_a, book_b, path_b, fingerprint FROM relation_pair"
                " WHERE prompt_version = %s AND status = 'ok'",
                (prompt_version,)).fetchall()
        return {f"{ba}:{pa}|{bb}:{pb}": fp for ba, pa, bb, pb, fp in rows}

    def start_run(self, book_id: int, provider: str, model: str,
                  prompt_version: str, total: int) -> int:
        """Opens a run, closing as `failed` any earlier run of the book still
        `running` (one worker per version: such a run's process died)."""
        with connect() as connection:
            run_id = connection.execute(
                "INSERT INTO relation_run (book_id, provider, model, prompt_version,"
                " status, pairs_total) VALUES (%s,%s,%s,%s,'running',%s) RETURNING id",
                (book_id, provider, model, prompt_version, total)).fetchone()[0]
            connection.execute(
                "UPDATE relation_run SET status = 'failed', finished_at = now(),"
                " error = %s WHERE book_id = %s AND status = 'running' AND id <> %s",
                (f"interrupted (superseded by run {run_id})", book_id, run_id))
        return run_id

    def save_pair(self, run_id: int, pair: PairInput, fingerprint: str,
                  relations: list[RelationDraft]) -> None:
        """Replaces the relations between the pair's claims and marks it `ok`,
        in one transaction."""
        a_ids = [c.id for c in pair.a.claims]
        b_ids = [c.id for c in pair.b.claims]
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM claim_relation"
                    " WHERE (claim_a = ANY(%s) AND claim_b = ANY(%s))"
                    "    OR (claim_a = ANY(%s) AND claim_b = ANY(%s))",
                    (a_ids, b_ids, b_ids, a_ids))
                for r in relations:
                    cursor.execute(
                        """
                        INSERT INTO claim_relation (claim_a, claim_b, relation,
                          quote_a, quote_b, note_pt, echo_score, run_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (claim_a, claim_b, relation) DO UPDATE SET
                          quote_a = EXCLUDED.quote_a, quote_b = EXCLUDED.quote_b,
                          note_pt = EXCLUDED.note_pt,
                          echo_score = EXCLUDED.echo_score, run_id = EXCLUDED.run_id
                        """,
                        (r.claim_a, r.claim_b, r.relation, r.quote_a, r.quote_b,
                         r.note_pt, pair.echo_score, run_id))
                self._mark(cursor, run_id, pair.key, fingerprint, "ok", None)

    def mark_failed(self, run_id: int, pair_key: str, fingerprint: str,
                    error: str) -> None:
        """The pair stays pending; relations of the same claims already
        written are kept (they cascade away only when the claims do)."""
        with connect() as connection:
            with connection.cursor() as cursor:
                self._mark(cursor, run_id, pair_key, fingerprint, "error", error)

    def update_run(self, run_id: int, counters: dict) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE relation_run SET pairs_done = %s, pairs_failed = %s,"
                " relations_kept = %s, relations_rejected = %s WHERE id = %s",
                (*_run_columns(counters), run_id))

    def finish_run(self, run_id: int, status: str, counters: dict,
                   error: str | None = None) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE relation_run SET status = %s, finished_at = now(),"
                " pairs_done = %s, pairs_failed = %s, relations_kept = %s,"
                " relations_rejected = %s, error = %s WHERE id = %s",
                (status, *_run_columns(counters), error, run_id))

    def summary(self, book_id: int, limit: int = 50) -> dict:
        """The book's last runs and the relations touching its claims, best
        echo first. Read only."""
        with connect() as connection:
            runs = connection.execute(
                f"SELECT {', '.join(_RUN_KEYS)} FROM relation_run"
                " WHERE book_id = %s ORDER BY id DESC LIMIT 5", (book_id,)).fetchall()
            rows = connection.execute(
                """
                SELECT r.relation, r.echo_score, r.note_pt,
                       ca.book_id, ca.path, ca.text_pt, r.quote_a,
                       cb.book_id, cb.path, cb.text_pt, r.quote_b
                  FROM claim_relation r
                  JOIN claim ca ON ca.id = r.claim_a
                  JOIN claim cb ON cb.id = r.claim_b
                 WHERE ca.book_id = %s OR cb.book_id = %s
                 ORDER BY r.echo_score DESC, r.id LIMIT %s
                """, (book_id, book_id, limit)).fetchall()
        return {
            "runs": [dict(zip(_RUN_KEYS, row)) for row in runs],
            "relations": [
                {"relation": rel, "echo_score": score, "note_pt": note,
                 "a": {"book_id": ab, "path": ap, "text_pt": at, "quote": aq},
                 "b": {"book_id": bb, "path": bp, "text_pt": bt, "quote": bq}}
                for rel, score, note, ab, ap, at, aq, bb, bp, bt, bq in rows],
        }

    @staticmethod
    def _mark(cursor, run_id: int, pair_key: str, fingerprint: str,
              status: str, error: str | None) -> None:
        book_a, path_a, book_b, path_b = split_pair_key(pair_key)
        cursor.execute(
            """
            INSERT INTO relation_pair (book_a, path_a, book_b, path_b, fingerprint,
              prompt_version, status, error, run_id)
            SELECT %s, %s, %s, %s, %s, r.prompt_version, %s, %s, r.id
              FROM relation_run r WHERE r.id = %s
            ON CONFLICT (book_a, path_a, book_b, path_b) DO UPDATE SET
              fingerprint = EXCLUDED.fingerprint,
              prompt_version = EXCLUDED.prompt_version, status = EXCLUDED.status,
              error = EXCLUDED.error, run_id = EXCLUDED.run_id, judged_at = now()
            """,
            (book_a, path_a, book_b, path_b, fingerprint, status, error, run_id))
        if cursor.rowcount != 1:
            # Raising rolls back the whole unit, including the relations.
            raise ValueError(f"relation run {run_id} does not exist")


def _run_columns(counters: dict) -> tuple[int, int, int, int]:
    """Strict on purpose: a renamed counter raises instead of storing zeros."""
    return (counters["pairs_done"], counters["pairs_failed"],
            counters["relations_kept"], counters["relations_rejected"])
