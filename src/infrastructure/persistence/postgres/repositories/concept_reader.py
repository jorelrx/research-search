"""Read-only access to concepts, positions and debates, for the forge.

Postgres only: the graph is derived, and these routes must keep answering
when it is down. No model is called anywhere here.
"""
from __future__ import annotations

from domain.annotation.concept_search import (
    EXACT_ALIAS, EXACT_LABEL, PREFIX_ALIAS, PREFIX_LABEL, ConceptHit,
)
from domain.thoughts.mind import NAMED_SPEAKERS, author_name, holder
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.name_aliases import NameAliases

_CLAIM_COLUMNS = "cl.id, cl.book_id, cl.path, cl.text_pt, cl.stance, cl.speaker, " \
                 "cl.speaker_name, cl.quote"


def _claim(row) -> dict:
    cid, book_id, path, text_pt, stance, speaker, name, quote = row
    return {"id": cid, "book_id": book_id, "path": path, "text_pt": text_pt,
            "stance": stance, "speaker": speaker, "speaker_name": name or "",
            "quote": quote}


def _unified(who: str, aliases: dict[str, str]) -> str:
    """A holder (from `holder`) with each name in its canonical form."""
    if who.startswith(("unnamed ", "unknown ")):
        return who
    return "; ".join(aliases.get(part, part) for part in who.split("; "))


class ConceptReader:
    """Implements `domain.annotation.ports.ConceptLexicon`, plus the
    positions and debate reads. Holders of positions and debate sides go
    through `NameAliases` (one per reader, so one per process in the
    container): "G. T. Fechner" and "Gustav Fechner" are one position. The
    `speaker_name` of each claim returned stays as recorded."""

    def __init__(self) -> None:
        self.aliases = NameAliases(self._speaker_fingerprint, self._speaker_names)

    @staticmethod
    def _speaker_fingerprint() -> tuple[int, int]:
        with connect() as connection:
            count, last = connection.execute(
                "SELECT count(*), coalesce(max(id), 0) FROM claim"
                " WHERE speaker = ANY(%s) AND speaker_name <> ''",
                (list(NAMED_SPEAKERS),)).fetchone()
        return int(count), int(last)

    @staticmethod
    def _speaker_names() -> tuple[dict[str, int], set[str]]:
        with connect() as connection:
            named = connection.execute(
                "SELECT speaker_name, count(*) FROM claim"
                " WHERE speaker = ANY(%s) AND speaker_name <> '' GROUP BY speaker_name",
                (list(NAMED_SPEAKERS),)).fetchall()
            catalogue = connection.execute(
                "SELECT DISTINCT a.name FROM book_author ba"
                " JOIN author a ON a.slug = ba.slug WHERE ba.contribution = 'author'"
            ).fetchall()
        counts: dict[str, int] = {}
        for raw, n in named:
            name = author_name(raw)
            if name:
                counts[name] = counts.get(name, 0) + int(n)
        return counts, {author_name(r[0]) for r in catalogue if author_name(r[0])}

    def lexical(self, key: str, limit: int) -> list[ConceptHit]:
        """`key` is `concept_key` of the query. Equal to the concept's key,
        its `label_pt_key` or a key merged into it is a `label` hit, equal to
        an alias an `alias` hit, and the same as prefixes score lower. Best
        hit per concept; books and claims counted by one GROUP BY over the
        candidates; most books, then most claims, break ties."""
        prefix = (key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                  + "%")
        with connect() as connection:
            rows = connection.execute(
                """
                WITH hits AS (
                  SELECT id AS cid, 'label' AS match, %(el)s::float8 AS score
                    FROM concept WHERE key = %(k)s
                  UNION ALL SELECT id, 'label', %(el)s FROM concept
                   WHERE coalesce(label_pt_key, '') = %(k)s
                  UNION ALL SELECT into_id, 'label', %(el)s FROM concept_merge
                   WHERE key = %(k)s
                  UNION ALL SELECT concept_id, 'alias', %(ea)s FROM concept_alias
                   WHERE key = %(k)s
                  UNION ALL SELECT id, 'label', %(pl)s FROM concept
                   WHERE key LIKE %(p)s
                  UNION ALL SELECT id, 'label', %(pl)s FROM concept
                   WHERE label_pt_key LIKE %(p)s
                  UNION ALL SELECT into_id, 'label', %(pl)s FROM concept_merge
                   WHERE key LIKE %(p)s
                  UNION ALL SELECT concept_id, 'alias', %(pa)s FROM concept_alias
                   WHERE key LIKE %(p)s
                ), best AS (
                  SELECT DISTINCT ON (cid) cid, match, score FROM hits
                   ORDER BY cid, score DESC, (match = 'label') DESC
                ), books AS (
                  SELECT concept_id, count(DISTINCT book_id) AS n FROM fragment_concept
                   WHERE concept_id IN (SELECT cid FROM best) GROUP BY concept_id
                ), claims AS (
                  SELECT concept_id, count(*) AS n FROM claim_concept
                   WHERE concept_id IN (SELECT cid FROM best) GROUP BY concept_id
                )
                SELECT best.cid, best.match, best.score FROM best
                  LEFT JOIN books ON books.concept_id = best.cid
                  LEFT JOIN claims ON claims.concept_id = best.cid
                 ORDER BY best.score DESC, coalesce(books.n, 0) DESC,
                          coalesce(claims.n, 0) DESC, best.cid
                 LIMIT %(limit)s
                """, {"k": key, "p": prefix, "limit": limit, "el": EXACT_LABEL,
                      "ea": EXACT_ALIAS, "pl": PREFIX_LABEL,
                      "pa": PREFIX_ALIAS}).fetchall()
        return [ConceptHit(int(cid), match, float(score)) for cid, match, score in rows]

    def canonical_many(self, ids: list[int]) -> dict[int, int]:
        """Live id -> itself; merged id -> its survivor; anything else absent
        (a merge recorded before `from_id` existed says nothing of its id)."""
        if not ids:
            return {}
        wanted = sorted({int(i) for i in ids})
        with connect() as connection:
            live = {r[0] for r in connection.execute(
                "SELECT id FROM concept WHERE id = ANY(%s)", (wanted,)).fetchall()}
            missing = [i for i in wanted if i not in live]
            merged = dict(connection.execute(
                "SELECT from_id, into_id FROM concept_merge WHERE from_id = ANY(%s)",
                (missing,)).fetchall()) if missing else {}
        return {**merged, **{i: i for i in live}}

    def concepts(self, ids: list[int]) -> dict[int, dict]:
        """The `ConceptOut` fields of each live id."""
        if not ids:
            return {}
        wanted = sorted({int(i) for i in ids})
        with connect() as connection:
            rows = connection.execute(
                """
                WITH aliases AS (
                  SELECT concept_id, array_agg(alias ORDER BY alias) AS a
                    FROM concept_alias WHERE concept_id = ANY(%(ids)s) GROUP BY concept_id
                ), books AS (
                  SELECT concept_id, count(DISTINCT book_id) AS n FROM fragment_concept
                   WHERE concept_id = ANY(%(ids)s) GROUP BY concept_id
                ), claims AS (
                  SELECT concept_id, count(*) AS n FROM claim_concept
                   WHERE concept_id = ANY(%(ids)s) GROUP BY concept_id
                )
                SELECT c.id, c.label_en, c.label_pt, coalesce(aliases.a, '{}'),
                       coalesce(books.n, 0), coalesce(claims.n, 0)
                  FROM concept c
                  LEFT JOIN aliases ON aliases.concept_id = c.id
                  LEFT JOIN books ON books.concept_id = c.id
                  LEFT JOIN claims ON claims.concept_id = c.id
                 WHERE c.id = ANY(%(ids)s)
                """, {"ids": wanted}).fetchall()
        return {cid: {"id": cid, "label_en": en, "label_pt": pt or "",
                      "aliases": list(aliases), "books": books, "claims": claims}
                for cid, en, pt, aliases, books, claims in rows}

    def canonical(self, concept_id: int) -> int | None:
        """The id itself when it exists, the survivor when it was merged
        away, None otherwise."""
        return self.canonical_many([concept_id]).get(concept_id)

    def concept(self, concept_id: int) -> dict | None:
        return self.concepts([concept_id]).get(concept_id)

    def claims_for(self, keys: list[tuple[int, str]]) -> dict[tuple[int, str], list[dict]]:
        """The claims of each (book_id, path), in one query; only fragments
        with a claim appear. `speaker_name` as recorded."""
        if not keys:
            return {}
        books = [b for b, _ in keys]
        paths = [p for _, p in keys]
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT cl.book_id, cl.path, cl.id, cl.speaker, cl.speaker_name,
                       cl.stance, cl.quote, cl.text_pt,
                       coalesce(json_agg(json_build_object(
                                  'id', c.id, 'label_en', c.label_en,
                                  'label_pt', c.label_pt) ORDER BY c.id)
                                FILTER (WHERE c.id IS NOT NULL), '[]'::json)
                  FROM (SELECT DISTINCT * FROM unnest(%s::int[], %s::text[])
                          AS k(book_id, path)) k
                  JOIN claim cl ON cl.book_id = k.book_id AND cl.path = k.path
                  LEFT JOIN claim_concept cc ON cc.claim_id = cl.id
                  LEFT JOIN concept c ON c.id = cc.concept_id
                 GROUP BY cl.id
                 ORDER BY cl.book_id, cl.path, cl.id
                """, (books, paths)).fetchall()
        out: dict[tuple[int, str], list[dict]] = {}
        for book_id, path, cid, speaker, name, stance, quote, text_pt, concepts in rows:
            out.setdefault((book_id, path), []).append({
                "id": cid, "speaker": speaker, "speaker_name": name or "",
                "stance": stance, "quote": quote, "text_pt": text_pt,
                "concepts": [{"id": c["id"], "label_en": c["label_en"],
                              "label_pt": c["label_pt"] or ""} for c in concepts]})
        return out

    def positions(self, concept_id: int, limit: int = 100,
                  book_ids: list[int] | None = None) -> list[dict]:
        """The concept's claims grouped by who holds them (`holder`, with
        names unified), per book; groups with most claims first. `book_ids`
        restricts the claims to those books before the limit."""
        aliases = self.aliases()
        books_clause = " AND cl.book_id = ANY(%s)" if book_ids else ""
        params = ((concept_id, list(book_ids), limit) if book_ids
                  else (concept_id, limit))
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_CLAIM_COLUMNS} FROM claim cl"
                " JOIN claim_concept cc ON cc.claim_id = cl.id"
                f" WHERE cc.concept_id = %s{books_clause}"
                " ORDER BY cl.book_id, cl.path, cl.id"
                " LIMIT %s", params).fetchall()
            books = self._books(connection, {r[1] for r in rows})
        groups: dict[tuple[str, int], dict] = {}
        for row in rows:
            claim = _claim(row)
            title, authors = books.get(claim["book_id"], ("", []))
            who = _unified(holder(claim["speaker"], claim["speaker_name"], authors),
                           aliases)
            group = groups.setdefault((who, claim["book_id"]), {
                "author": who, "book_id": claim["book_id"], "title": title,
                "claims": []})
            group["claims"].append({k: v for k, v in claim.items() if k != "book_id"})
        return sorted(groups.values(),
                      key=lambda g: (-len(g["claims"]), g["book_id"], g["author"]))

    def debate(self, concept_id: int, limit: int = 50) -> list[dict]:
        """Relations whose two claims are both about the concept; each side's
        `author` with names unified."""
        aliases = self.aliases()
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
                    "author": _unified(holder(claim["speaker"], claim["speaker_name"],
                                              authors), aliases)}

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
