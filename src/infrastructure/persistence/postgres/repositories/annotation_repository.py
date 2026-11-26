"""Persistence for LLM annotations: concepts, anchored claims, and resume state.

Rows reference `book`, never `fragment`: a reingest rewrites the fragments, and
the model's work is matched back to the text by (book_id, path, text_sha).
"""
from __future__ import annotations

from domain.annotation.anchor import concept_key
from domain.annotation.drafts import ClaimDraft, ConceptDraft
from domain.annotation.resolution import (
    LINK_KINDS, MERGE_METHODS, ConceptLabel, reoriented,
)
from infrastructure.persistence.postgres.connection import connect


class AnnotationRepository:
    """Implements `domain.annotation.ports.AnnotationStore` and
    `domain.annotation.ports.ConceptStore`."""

    def done(self, book_id: int, prompt_version: str) -> dict[str, str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT path, text_sha FROM fragment_annotation"
                " WHERE book_id = %s AND prompt_version = %s AND status = 'ok'",
                (book_id, prompt_version),
            ).fetchall()
        return {path: sha for path, sha in rows}

    def start_run(self, book_id: int, provider: str, model: str,
                  prompt_version: str, total: int) -> int:
        """Opens a run, closing as `failed` any earlier run of the book still
        marked `running`: one worker per version (the advisory lock in
        `worker_lock.py`) means such a run belongs to a process that died."""
        with connect() as connection:
            run_id = connection.execute(
                "INSERT INTO annotation_run (book_id, provider, model,"
                " prompt_version, status, fragments_total)"
                " VALUES (%s,%s,%s,%s,'running',%s) RETURNING id",
                (book_id, provider, model, prompt_version, total),
            ).fetchone()[0]
            connection.execute(
                "UPDATE annotation_run SET status = 'failed', finished_at = now(),"
                " error = %s WHERE book_id = %s AND status = 'running' AND id <> %s",
                (f"interrupted (superseded by run {run_id})", book_id, run_id),
            )
        return run_id

    def save_fragment(self, run_id: int, book_id: int, path: str, sha: str,
                      concepts: list[ConceptDraft],
                      claims: list[ClaimDraft]) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                self._clear_fragment(cursor, book_id, path)
                concept_ids: dict[str, int] = {}
                for draft in concepts:
                    key = concept_key(draft.label_en)
                    if not key:
                        continue
                    concept_id = self._concept_id(cursor, key, draft)
                    concept_ids[key] = concept_id
                    for alias in draft.aliases_pt:
                        alias_key = concept_key(alias)
                        if not alias_key:
                            continue
                        cursor.execute(
                            "INSERT INTO concept_alias (concept_id, alias, key)"
                            " VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            (concept_id, alias, alias_key),
                        )
                    cursor.execute(
                        "INSERT INTO fragment_concept (book_id, path, concept_id, quote)"
                        " VALUES (%s,%s,%s,%s)"
                        " ON CONFLICT (book_id, path, concept_id) DO NOTHING",
                        (book_id, path, concept_id, draft.quote),
                    )
                for claim in claims:
                    cursor.execute(
                        "INSERT INTO claim (book_id, path, text_pt, stance, speaker,"
                        " speaker_name, quote, run_id)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                        (book_id, path, claim.text_pt, claim.stance, claim.speaker,
                         claim.speaker_name, claim.quote, run_id),
                    )
                    claim_id = cursor.fetchone()[0]
                    for label in claim.concepts:
                        concept_id = concept_ids.get(concept_key(label))
                        if concept_id is None:
                            continue
                        cursor.execute(
                            "INSERT INTO claim_concept (claim_id, concept_id)"
                            " VALUES (%s,%s) ON CONFLICT DO NOTHING",
                            (claim_id, concept_id),
                        )
                self._mark(cursor, run_id, book_id, path, sha, "ok", None)

    def mark_failed(self, run_id: int, book_id: int, path: str, sha: str,
                    error: str) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT text_sha FROM fragment_annotation"
                    " WHERE book_id = %s AND path = %s", (book_id, path))
                row = cursor.fetchone()
                # Concepts and claims of the same text are still a good reading
                # (force=true or a prompt bump failed to replace them); only
                # those of a text that changed are stale.
                if row is None or row[0] != sha:
                    self._clear_fragment(cursor, book_id, path)
                self._mark(cursor, run_id, book_id, path, sha, "error", error)

    def prune(self, book_id: int, keep: dict[str, str]) -> int:
        """Drops annotations of paths that vanished or whose text changed."""
        paths = list(keep)
        shas = [keep[path] for path in paths]
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT a.path FROM fragment_annotation a
                     WHERE a.book_id = %s AND NOT EXISTS (
                       SELECT 1 FROM unnest(%s::text[], %s::text[]) AS k(path, sha)
                        WHERE k.path = a.path AND k.sha = a.text_sha)
                    """,
                    (book_id, paths, shas),
                )
                stale = [row[0] for row in cursor.fetchall()]
                for path in stale:
                    self._clear_fragment(cursor, book_id, path)
                    cursor.execute(
                        "DELETE FROM fragment_annotation"
                        " WHERE book_id = %s AND path = %s",
                        (book_id, path),
                    )
        return len(stale)

    def update_run(self, run_id: int, counters: dict) -> None:
        """The counters so far, written per batch: a killed process keeps them."""
        with connect() as connection:
            connection.execute(
                "UPDATE annotation_run SET fragments_done = %s, fragments_failed = %s,"
                " concepts_kept = %s, claims_kept = %s, quotes_rejected = %s"
                " WHERE id = %s",
                (*_run_columns(counters), run_id),
            )

    def finish_run(self, run_id: int, status: str, counters: dict,
                   error: str | None = None) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE annotation_run SET status = %s, finished_at = now(),"
                " fragments_done = %s, fragments_failed = %s, concepts_kept = %s,"
                " claims_kept = %s, quotes_rejected = %s, error = %s WHERE id = %s",
                (status, *_run_columns(counters), error, run_id),
            )

    def summary(self, book_id: int, limit: int = 50) -> dict:
        with connect() as connection:
            runs = connection.execute(
                "SELECT id, provider, model, prompt_version, status, started_at,"
                " finished_at, fragments_total, fragments_done, fragments_failed,"
                " concepts_kept, claims_kept, quotes_rejected, error"
                " FROM annotation_run WHERE book_id = %s ORDER BY id DESC LIMIT 5",
                (book_id,),
            ).fetchall()
            counts = dict(connection.execute(
                "SELECT status, count(*) FROM fragment_annotation"
                " WHERE book_id = %s GROUP BY status", (book_id,)).fetchall())
            concepts = connection.execute(
                "SELECT c.label_en, c.label_pt, count(*) AS n"
                " FROM fragment_concept fc JOIN concept c ON c.id = fc.concept_id"
                " WHERE fc.book_id = %s GROUP BY c.id, c.label_en, c.label_pt"
                " ORDER BY n DESC, c.label_en LIMIT %s",
                (book_id, limit),
            ).fetchall()
            claims = connection.execute(
                "SELECT cl.path, cl.text_pt, cl.stance, cl.speaker, cl.speaker_name,"
                " cl.quote, coalesce(array_agg(c.label_en ORDER BY c.label_en)"
                "   FILTER (WHERE c.label_en IS NOT NULL), '{}')"
                " FROM claim cl"
                " LEFT JOIN claim_concept cc ON cc.claim_id = cl.id"
                " LEFT JOIN concept c ON c.id = cc.concept_id"
                " WHERE cl.book_id = %s GROUP BY cl.id ORDER BY cl.path, cl.id LIMIT %s",
                (book_id, limit),
            ).fetchall()
        run_keys = ("id", "provider", "model", "prompt_version", "status",
                    "started_at", "finished_at", "fragments_total", "fragments_done",
                    "fragments_failed", "concepts_kept", "claims_kept",
                    "quotes_rejected", "error")
        return {
            "runs": [dict(zip(run_keys, row)) for row in runs],
            "fragments": {"ok": counts.get("ok", 0), "error": counts.get("error", 0)},
            "concepts": [{"label_en": en, "label_pt": pt, "fragments": n}
                         for en, pt, n in concepts],
            "claims": [{"path": p, "text_pt": t, "stance": st, "speaker": sp,
                        "speaker_name": sn, "quote": q, "concepts": list(cs)}
                       for p, t, st, sp, sn, q, cs in claims],
        }

    @staticmethod
    def _concept_id(cursor, key: str, draft: ConceptDraft) -> int:
        """The concept a label lands on: the survivor of a merge when the key
        was merged away, otherwise the concept with that key (created if new)."""
        cursor.execute("SELECT into_id FROM concept_merge WHERE key = %s", (key,))
        merged = cursor.fetchone()
        pt_key = concept_key(draft.label_pt)
        if merged is not None:
            cursor.execute(
                "UPDATE concept SET label_pt = %s, label_pt_key = %s"
                " WHERE id = %s AND label_pt = ''",
                (draft.label_pt, pt_key, merged[0]))
            return merged[0]
        # `label_pt_key` follows whichever `label_pt` the row ends up with.
        cursor.execute(
            """
            INSERT INTO concept (key, label_en, label_pt, label_pt_key)
            VALUES (%s,%s,%s,%s)
            ON CONFLICT (key) DO UPDATE SET
              label_pt = COALESCE(NULLIF(concept.label_pt, ''), EXCLUDED.label_pt),
              label_pt_key = CASE WHEN concept.label_pt = ''
                                  THEN EXCLUDED.label_pt_key
                                  ELSE concept.label_pt_key END
            RETURNING id
            """,
            (key, draft.label_en, draft.label_pt, pt_key),
        )
        return cursor.fetchone()[0]

    def backfill_label_pt_keys(self, batch: int = 1000) -> int:
        """Fills `concept.label_pt_key` where it is NULL (rows written before
        the column existed); returns how many rows it filled."""
        filled = 0
        while True:
            with connect() as connection:
                rows = connection.execute(
                    "SELECT id, label_pt FROM concept WHERE label_pt_key IS NULL"
                    " ORDER BY id LIMIT %s", (batch,)).fetchall()
                if not rows:
                    return filled
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "UPDATE concept SET label_pt_key = %s WHERE id = %s",
                        [(concept_key(pt or ""), cid) for cid, pt in rows])
            filled += len(rows)

    # -- concept resolution ------------------------------------------------

    def labels(self) -> list[ConceptLabel]:
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.key, c.label_en, c.label_pt,
                       count(DISTINCT fc.book_id), count(fc.concept_id),
                       (array_agg(fc.quote ORDER BY fc.book_id, fc.path)
                          FILTER (WHERE fc.quote IS NOT NULL))[1:2]
                  FROM concept c
                  LEFT JOIN fragment_concept fc ON fc.concept_id = c.id
                 GROUP BY c.id ORDER BY c.id
                """).fetchall()
        return [ConceptLabel(id=r[0], key=r[1], label_en=r[2], label_pt=r[3],
                             books=int(r[4]), fragments=int(r[5]),
                             quotes=tuple(r[6] or ()))
                for r in rows]

    def merge(self, from_id: int, into_id: int, method: str, score: float,
              prompt_version: str = "") -> None:
        if from_id == into_id:
            raise ValueError(f"cannot merge concept {from_id} into itself")
        if method not in MERGE_METHODS:
            raise ValueError(f"unknown merge method {method!r}")
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT key, label_en, label_pt FROM concept "
                               "WHERE id = %s FOR UPDATE", (from_id,))
                gone = cursor.fetchone()
                cursor.execute("SELECT 1 FROM concept WHERE id = %s FOR UPDATE",
                               (into_id,))
                if gone is None or cursor.fetchone() is None:
                    raise ValueError(f"merge {from_id} -> {into_id}: unknown concept")
                key, label_en, label_pt = gone
                # Earlier merges into the one going away follow it, or the
                # DELETE below would cascade them away and break the chain.
                cursor.execute("UPDATE concept_merge SET into_id = %s WHERE into_id = %s",
                               (into_id, from_id))
                cursor.execute(
                    """
                    INSERT INTO concept_merge (key, into_id, method, score,
                      prompt_version, from_id)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (key) DO UPDATE SET into_id = EXCLUDED.into_id,
                      method = EXCLUDED.method, score = EXCLUDED.score,
                      prompt_version = EXCLUDED.prompt_version,
                      from_id = EXCLUDED.from_id, merged_at = now()
                    """, (key, into_id, method, score, prompt_version, from_id))
                cursor.execute(
                    "INSERT INTO fragment_concept (book_id, path, concept_id, quote) "
                    "SELECT book_id, path, %s, quote FROM fragment_concept "
                    "WHERE concept_id = %s ON CONFLICT DO NOTHING", (into_id, from_id))
                cursor.execute(
                    "INSERT INTO claim_concept (claim_id, concept_id) "
                    "SELECT claim_id, %s FROM claim_concept WHERE concept_id = %s "
                    "ON CONFLICT DO NOTHING", (into_id, from_id))
                cursor.execute(
                    "INSERT INTO concept_alias (concept_id, alias, key) "
                    "SELECT %s, alias, key FROM concept_alias WHERE concept_id = %s "
                    "ON CONFLICT DO NOTHING", (into_id, from_id))
                # Both labels of the concept going away become aliases, so a
                # search in either language still finds the survivor.
                for alias in (label_en, label_pt):
                    alias_key = concept_key(alias)
                    if alias_key:
                        cursor.execute(
                            "INSERT INTO concept_alias (concept_id, alias, key) "
                            "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            (into_id, alias, alias_key))
                cursor.execute(
                    "INSERT INTO concept_link (a_id, b_id, kind) "
                    "SELECT %(into)s, b_id, kind FROM concept_link "
                    "WHERE a_id = %(gone)s AND b_id <> %(into)s "
                    "UNION SELECT a_id, %(into)s, kind FROM concept_link "
                    "WHERE b_id = %(gone)s AND a_id <> %(into)s "
                    "ON CONFLICT DO NOTHING", {"into": into_id, "gone": from_id})
                cursor.execute("DELETE FROM concept WHERE id = %s", (from_id,))

    def link(self, a_id: int, b_id: int, kind: str) -> None:
        if kind not in LINK_KINDS:
            raise ValueError(f"unknown link kind {kind!r}")
        with connect() as connection:
            connection.execute(
                "INSERT INTO concept_link (a_id, b_id, kind) VALUES (%s,%s,%s) "
                "ON CONFLICT DO NOTHING", (a_id, b_id, kind))

    def judged(self, prompt_version: str) -> dict[tuple[str, str], str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT a_key, b_key, verdict FROM concept_judgement"
                " WHERE prompt_version = %s", (prompt_version,)).fetchall()
        return {(a, b): verdict for a, b, verdict in rows}

    def record_verdict(self, a_key: str, b_key: str, verdict: str,
                       prompt_version: str) -> None:
        first, second = sorted((a_key, b_key))
        # Stored from the first key to the second: a pair asked the other way
        # round turns `broader` into `narrower`, so a replay keeps direction.
        verdict = reoriented(verdict, a_key > b_key)
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO concept_judgement (a_key, b_key, verdict, prompt_version)
                VALUES (%s,%s,%s,%s)
                ON CONFLICT (a_key, b_key, prompt_version) DO UPDATE SET
                  verdict = EXCLUDED.verdict, judged_at = now()
                """, (first, second, verdict, prompt_version))

    @staticmethod
    def _clear_fragment(cursor, book_id: int, path: str) -> None:
        cursor.execute("DELETE FROM fragment_concept WHERE book_id = %s AND path = %s",
                       (book_id, path))
        cursor.execute("DELETE FROM claim WHERE book_id = %s AND path = %s",
                       (book_id, path))

    @staticmethod
    def _mark(cursor, run_id: int, book_id: int, path: str, sha: str,
              status: str, error: str | None) -> None:
        cursor.execute(
            """
            INSERT INTO fragment_annotation
              (book_id, path, text_sha, prompt_version, model, run_id, status, error)
            SELECT %s, %s, %s, r.prompt_version, r.model, r.id, %s, %s
              FROM annotation_run r WHERE r.id = %s
            ON CONFLICT (book_id, path) DO UPDATE SET
              text_sha = EXCLUDED.text_sha, prompt_version = EXCLUDED.prompt_version,
              model = EXCLUDED.model, run_id = EXCLUDED.run_id,
              status = EXCLUDED.status, error = EXCLUDED.error, annotated_at = now()
            """,
            (book_id, path, sha, status, error, run_id),
        )
        if cursor.rowcount != 1:
            # Raising rolls back the whole unit, including the rows just written.
            raise ValueError(f"annotation run {run_id} does not exist")


def _run_columns(counters: dict) -> tuple[int, int, int, int, int]:
    """Strict on purpose: a renamed counter raises instead of storing zeros."""
    return (counters["fragments_done"], counters["fragments_failed"],
            counters["concepts_kept"], counters["claims_kept"],
            counters["quotes_rejected"])
