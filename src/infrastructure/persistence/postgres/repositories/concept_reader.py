"""Read-only access to concepts, positions and debates, for the forge.

Postgres only: the graph is derived, and these routes must keep answering
when it is down. No model is called anywhere here.
"""
from __future__ import annotations

from domain.thoughts.mind import author_name, holder
from infrastructure.persistence.postgres.connection import connect

_CONCEPT_SELECT = """
SELECT c.id, c.label_en, c.label_pt,
       coalesce((SELECT array_agg(alias ORDER BY alias) FROM concept_alias
                  WHERE concept_id = c.id), '{}'),
       (SELECT count(DISTINCT book_id) FROM fragment_concept WHERE concept_id = c.id),
       (SELECT count(*) FROM claim_concept WHERE concept_id = c.id)
"""
_CLAIM_COLUMNS = "cl.id, cl.book_id, cl.path, cl.text_pt, cl.stance, cl.speaker, " \
                 "cl.speaker_name, cl.quote"


def _concept(row) -> dict:
    cid, en, pt, aliases, books, claims = row[:6]
    return {"id": cid, "label_en": en, "label_pt": pt or "",
            "aliases": list(aliases), "books": books, "claims": claims}


def _claim(row) -> dict:
    cid, book_id, path, text_pt, stance, speaker, name, quote = row
    return {"id": cid, "book_id": book_id, "path": path, "text_pt": text_pt,
            "stance": stance, "speaker": speaker, "speaker_name": name or "",
            "quote": quote}


class ConceptReader:
    def search(self, key: str, limit: int = 20) -> list[dict]:
        """`key` is `concept_key` of the query. Matches the concept's own key,
        its aliases and the keys merged into it: equal first, then prefix;
        within each, most books, then most claims."""
        with connect() as connection:
            rows = connection.execute(
                f"""
                WITH hits AS (
                  SELECT id AS cid, 0 AS rank FROM concept WHERE key = %(k)s
                  UNION ALL SELECT concept_id, 0 FROM concept_alias WHERE key = %(k)s
                  UNION ALL SELECT into_id, 0 FROM concept_merge WHERE key = %(k)s
                  UNION ALL SELECT id, 1 FROM concept WHERE key LIKE %(p)s
                  UNION ALL SELECT concept_id, 1 FROM concept_alias WHERE key LIKE %(p)s
                  UNION ALL SELECT into_id, 1 FROM concept_merge WHERE key LIKE %(p)s
                ), best AS (SELECT cid, min(rank) AS rank FROM hits GROUP BY cid),
                ranked AS (
                  {_CONCEPT_SELECT}, best.rank
                  FROM best JOIN concept c ON c.id = best.cid
                )
                SELECT * FROM ranked
                ORDER BY rank, 5 DESC, 6 DESC, 1 LIMIT %(limit)s
                """, {"k": key, "p": key.replace("%", "").replace("_", "") + "%",
                      "limit": limit}).fetchall()
        return [_concept(row) for row in rows]

    def canonical(self, concept_id: int) -> int | None:
        """The id itself when it exists, the survivor when it was merged
        away, None otherwise."""
        with connect() as connection:
            if connection.execute("SELECT 1 FROM concept WHERE id = %s",
                                  (concept_id,)).fetchone():
                return concept_id
            row = connection.execute(
                "SELECT into_id FROM concept_merge WHERE from_id = %s",
                (concept_id,)).fetchone()
        return row[0] if row else None

    def concept(self, concept_id: int) -> dict | None:
        with connect() as connection:
            row = connection.execute(
                f"{_CONCEPT_SELECT} FROM concept c WHERE c.id = %s",
                (concept_id,)).fetchone()
        return _concept(row) if row else None

    def positions(self, concept_id: int, limit: int = 100) -> list[dict]:
        """The concept's claims grouped by who holds them (`holder`), per
        book; groups with most claims first."""
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_CLAIM_COLUMNS} FROM claim cl"
                " JOIN claim_concept cc ON cc.claim_id = cl.id"
                " WHERE cc.concept_id = %s ORDER BY cl.book_id, cl.path, cl.id"
                " LIMIT %s", (concept_id, limit)).fetchall()
            books = self._books(connection, {r[1] for r in rows})
        groups: dict[tuple[str, int], dict] = {}
        for row in rows:
            claim = _claim(row)
            title, authors = books.get(claim["book_id"], ("", []))
            who = holder(claim["speaker"], claim["speaker_name"], authors)
            group = groups.setdefault((who, claim["book_id"]), {
                "author": who, "book_id": claim["book_id"], "title": title,
                "claims": []})
            group["claims"].append({k: v for k, v in claim.items() if k != "book_id"})
        return sorted(groups.values(),
                      key=lambda g: (-len(g["claims"]), g["book_id"], g["author"]))

    def debate(self, concept_id: int, limit: int = 50) -> list[dict]:
        """Relations whose two claims are both about the concept."""
        with connect() as connection:
            rows = connection.execute(
                f"""
                SELECT r.relation, r.quote_a, r.quote_b, r.note_pt, r.echo_score,
                       {_CLAIM_COLUMNS},
                       {_CLAIM_COLUMNS.replace("cl.", "cb.")}
                  FROM claim_relation r
                  JOIN claim cl ON cl.id = r.claim_a
                  JOIN claim cb ON cb.id = r.claim_b
                  JOIN claim_concept xa ON xa.claim_id = cl.id AND xa.concept_id = %(c)s
                  JOIN claim_concept xb ON xb.claim_id = cb.id AND xb.concept_id = %(c)s
                 ORDER BY r.echo_score DESC, r.id LIMIT %(limit)s
                """, {"c": concept_id, "limit": limit}).fetchall()
            books = self._books(connection, {r[6] for r in rows} | {r[14] for r in rows})

        def side(values) -> dict:
            claim = _claim(values)
            title, authors = books.get(claim["book_id"], ("", []))
            return {**claim, "title": title,
                    "author": holder(claim["speaker"], claim["speaker_name"], authors)}

        return [{"relation": r[0], "quote_a": r[1], "quote_b": r[2],
                 "note_pt": r[3], "echo_score": float(r[4]),
                 "a": side(r[5:13]), "b": side(r[13:21])} for r in rows]

    @staticmethod
    def _books(connection, ids: set[int]) -> dict[int, tuple[str, list[str]]]:
        if not ids:
            return {}
        rows = connection.execute(
            "SELECT b.id, b.title, coalesce(array_agg(a.name ORDER BY a.name)"
            "   FILTER (WHERE a.name IS NOT NULL), '{}')"
            " FROM book b"
            " LEFT JOIN book_author ba ON ba.book_id = b.id AND ba.contribution = 'author'"
            " LEFT JOIN author a ON a.slug = ba.slug"
            " WHERE b.id = ANY(%s) GROUP BY b.id", (list(ids),)).fetchall()
        return {i: (title or "", [author_name(n) for n in names])
                for i, title, names in rows}
