"""The derived graph: structure, echoes, and nothing that is not recomputable.

Everything this class writes can be rebuilt from Postgres and Qdrant, which is
the property that makes a third store affordable at all. Losing this database
costs index queries, never data.
"""
from __future__ import annotations

from pathlib import Path

from domain.thoughts.echo import Echo, book_of
from infrastructure.config.settings import settings
from infrastructure.persistence.neo4j.driver import driver

_CONSTRAINTS = Path(__file__).resolve().parents[1] / "constraints.cypher"
_BATCH = 500


class GraphRepository:
    """Implements `domain.thoughts.ports.GraphWriter` and `EchoReader`.

    One graph per acervo version: every node carries `v`, and every statement
    below scopes by it, so two versions living in the same Neo4j never see
    each other's nodes or edges.
    """

    def __init__(self, version: str | None = None) -> None:
        self.v = version or settings().acervo_version

    def apply_constraints(self) -> None:
        statements = [s.strip() for s in _CONSTRAINTS.read_text(
            encoding="utf-8").split(";") if s.strip()]
        with driver().session() as session:
            for statement in statements:
                session.run(statement).consume()

    def upsert_structure(self, book: dict, fragments: list) -> None:
        """Book -> Division -> Fragment, from rows already in Postgres.

        `MERGE` throughout: re-running a link job must not double anything.
        """
        rows = [
            {"key": f["key"], "book_id": f["book_id"], "path": f["path"],
             "division_path": f["division_path"] or "",
             "division_title": f["division_title"] or "",
             "role": f["role"], "order": f["global_order"],
             "words": f["word_count"]}
            for f in fragments
        ]
        with driver().session() as session:
            session.run(
                "MERGE (b:Book {v: $v, id: $id}) "
                "SET b.title = $title, b.language = $language, b.year = $year",
                v=self.v, **book).consume()
            for start in range(0, len(rows), _BATCH):
                session.run(
                    "UNWIND $rows AS row "
                    "MATCH (b:Book {v: $v, id: row.book_id}) "
                    "MERGE (d:Division {v: $v, book_id: row.book_id, "
                    "                   path: row.division_path}) "
                    "SET d.title = row.division_title, d.role = row.role "
                    "MERGE (b)-[:HAS_DIVISION]->(d) "
                    "MERGE (f:Fragment {v: $v, key: row.key}) "
                    "SET f.book_id = row.book_id, f.path = row.path, "
                    "    f.order = row.order, f.words = row.words "
                    "MERGE (d)-[:HAS_FRAGMENT]->(f)",
                    rows=rows[start:start + _BATCH], v=self.v).consume()

    def replace_echoes(self, book_id: int, echoes: list[Echo]) -> int:
        """Wipe every edge touching this book, then write the given ones.

        Destructive within the book's scope on purpose: a link job re-run must
        produce the same graph, not a superset of two runs.

        Both endpoints are `MERGE`d by key rather than `MATCH`ed, on purpose:
        Qdrant's kNN is not symmetric, so a pair can be discovered from only
        one side, and that side is not necessarily this book. If the *other*
        book's fragment doesn't exist yet — it has never been through its own
        `upsert_structure` — a `MATCH` would silently fail both the node
        lookup and the edge write, and the pair would be lost for good rather
        than merely delayed: nothing would re-discover it once this book's
        own link job has already run and moved on. `MERGE ... ON CREATE SET`
        instead plants a **stub** Fragment node carrying only `key` and
        `book_id` — enough to hold the edge — which is silently completed
        (`path`, `order`, `words` filled in) the first time that other book's
        own `upsert_structure` runs, via the same `MERGE (f:Fragment {key:
        ...})` it already does. A Fragment with no `path` is not a corrupt
        graph; it is a book that hasn't been linked yet.
        """
        rows = [{"src": e.src_key, "dst": e.dst_key, "score": e.score,
                 "src_book": book_of(e.src_key), "dst_book": book_of(e.dst_key)}
                for e in echoes]
        with driver().session() as session:
            session.run(
                "MATCH (f:Fragment {v: $v, book_id: $book_id})-[r:ECHOES]-() "
                "DELETE r",
                v=self.v, book_id=book_id).consume()
            for start in range(0, len(rows), _BATCH):
                session.run(
                    "UNWIND $rows AS row "
                    "MERGE (a:Fragment {v: $v, key: row.src}) "
                    "ON CREATE SET a.book_id = row.src_book "
                    "MERGE (b:Fragment {v: $v, key: row.dst}) "
                    "ON CREATE SET b.book_id = row.dst_book "
                    "MERGE (a)-[e:ECHOES]->(b) "
                    "SET e.score = row.score",
                    rows=rows[start:start + _BATCH], v=self.v).consume()
        return len(rows)

    def delete_for_book(self, book_id: int) -> None:
        """Everything the book put in the graph, edges included.

        `DETACH DELETE` on the fragments takes their ECHOES with them, which is
        what keeps a removed book from leaving an edge pointing at a fragment
        that no longer exists anywhere.
        """
        with driver().session() as session:
            session.run(
                "MATCH (f:Fragment {v: $v, book_id: $book_id}) DETACH DELETE f",
                v=self.v, book_id=book_id).consume()
            session.run(
                "MATCH (d:Division {v: $v, book_id: $book_id}) DETACH DELETE d",
                v=self.v, book_id=book_id).consume()
            session.run(
                "MATCH (b:Book {v: $v, id: $book_id}) DETACH DELETE b",
                v=self.v, book_id=book_id).consume()

    def for_book(self, book_id: int, limit: int = 50) -> list[Echo]:
        """Edges touching this book, read without direction.

        The stored direction is an artefact of deduplication, so a read that
        respected it would hide half the book's echoes.
        """
        with driver().session() as session:
            rows = session.run(
                "MATCH (f:Fragment {v: $v, book_id: $book_id})"
                "-[e:ECHOES]-(o:Fragment {v: $v}) "
                "RETURN f.key AS src, o.key AS dst, e.score AS score "
                "ORDER BY score DESC, src, dst LIMIT $limit",
                v=self.v, book_id=book_id, limit=limit).data()
        return [Echo(r["src"], r["dst"], float(r["score"])) for r in rows]

    def fragment_count(self, book_id: int) -> int:
        with driver().session() as session:
            row = session.run(
                "MATCH (f:Fragment {v: $v, book_id: $book_id}) RETURN count(f) AS n",
                v=self.v, book_id=book_id).single()
        return int(row["n"])

    def counts(self) -> dict:
        """Independent subqueries on purpose.

        Chaining `MATCH` clauses makes each one a filter on the previous, so an
        empty relationship type would drop every row and return no result at
        all — a count of zero must come back as zero, not as `None`.
        """
        with driver().session() as session:
            row = session.run(
                "CALL { MATCH (f:Fragment {v: $v}) RETURN count(f) AS fragments } "
                "CALL { MATCH (:Fragment {v: $v})-[e:ECHOES]->(:Fragment {v: $v}) "
                "       RETURN count(e) AS echoes } "
                "RETURN fragments, echoes", v=self.v).single()
        return {"fragments": int(row["fragments"]),
                "echoes": int(row["echoes"])}
