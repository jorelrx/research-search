"""The derived graph: structure, echoes, and nothing that is not recomputable.

Everything this class writes can be rebuilt from Postgres and Qdrant, which is
the property that makes a third store affordable at all. Losing this database
costs index queries, never data.
"""
from __future__ import annotations

from pathlib import Path

from domain.relations.drafts import RELATIONS
from domain.thoughts.echo import Echo, book_of
from infrastructure.config.settings import settings
from infrastructure.persistence.neo4j.driver import driver

_CONSTRAINTS = Path(__file__).resolve().parents[1] / "constraints.cypher"
_BATCH = 500
_MIND_BATCH = 1000

# The max of an edge's non-null sides; null when both are. Cypher's `max()` is
# an aggregate, so the scalar version is spelled out.
_MAX_SIDE = ("CASE WHEN r.s_src IS NULL THEN r.s_dst "
             "WHEN r.s_dst IS NULL OR r.s_src >= r.s_dst THEN r.s_src "
             "ELSE r.s_dst END")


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
        The book's own Fragment/Division nodes whose key/path is not in
        `fragments` are pruned first, edges and all: after a re-chunk they
        name text that no longer exists, and nothing else would remove them.
        A stub planted by another book's echoes falls under the same rule —
        if its key is not among this book's fragments, its edge points at
        nothing.
        """
        rows = [
            {"key": f["key"], "book_id": f["book_id"], "path": f["path"],
             "division_path": f["division_path"] or "",
             "division_title": f["division_title"] or "",
             "role": f["role"], "order": f["global_order"],
             "words": f["word_count"]}
            for f in fragments
        ]
        keys = [row["key"] for row in rows]
        paths = sorted({row["division_path"] for row in rows})
        with driver().session() as session:
            session.run(
                "MATCH (f:Fragment {v: $v, book_id: $id}) "
                "WHERE NOT f.key IN $keys DETACH DELETE f",
                v=self.v, id=book["id"], keys=keys).consume()
            session.run(
                "MATCH (d:Division {v: $v, book_id: $id}) "
                "WHERE NOT d.path IN $paths DETACH DELETE d",
                v=self.v, id=book["id"], paths=paths).consume()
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
        """Replace this book's *side* of its edges; keep the other book's.

        Qdrant's kNN is not symmetric, so a pair can be discovered from only
        one side. Each edge therefore carries one score per side: `s_src`,
        what the edge's src book (the lower id, see `aggregate`) found when it
        was linked, and `s_dst`, what the dst book found. `score` is the max
        of the non-null sides, kept in sync on every write, and is what
        readers see. The graph is the union of both sides' hits, so it does
        not depend on the order the books were linked in.

        Destructive within this book's side on purpose: a link job re-run must
        produce the same graph, not a superset of two runs. This book's side
        is cleared on every edge touching it, an edge left with no side at
        all is deleted, then this book's hits are written. One transaction, so
        no reader sees an edge whose `score` lags its sides.

        Both endpoints are `MERGE`d by key rather than `MATCH`ed, on purpose:
        the pair may be this book's discovery alone. If the *other*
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
        rows: dict[str, list[dict]] = {"src": [], "dst": []}
        for e in echoes:
            side = "src" if book_of(e.src_key) == book_id else "dst"
            rows[side].append({
                "src": e.src_key, "dst": e.dst_key, "score": e.score,
                "src_book": book_of(e.src_key), "dst_book": book_of(e.dst_key)})
        with driver().session() as session, session.begin_transaction() as tx:
            tx.run(
                "MATCH (:Fragment {v: $v, book_id: $book_id})-[r:ECHOES]->() "
                "SET r.s_src = null",
                v=self.v, book_id=book_id).consume()
            tx.run(
                "MATCH ()-[r:ECHOES]->(:Fragment {v: $v, book_id: $book_id}) "
                "SET r.s_dst = null",
                v=self.v, book_id=book_id).consume()
            tx.run(
                "MATCH (:Fragment {v: $v, book_id: $book_id})-[r:ECHOES]-() "
                "WITH DISTINCT r "
                f"SET r.score = {_MAX_SIDE} "
                "WITH r WHERE r.score IS NULL DELETE r",
                v=self.v, book_id=book_id).consume()
            for side, side_rows in rows.items():
                for start in range(0, len(side_rows), _BATCH):
                    tx.run(
                        "UNWIND $rows AS row "
                        "MERGE (a:Fragment {v: $v, key: row.src}) "
                        "ON CREATE SET a.book_id = row.src_book "
                        "MERGE (b:Fragment {v: $v, key: row.dst}) "
                        "ON CREATE SET b.book_id = row.dst_book "
                        "MERGE (a)-[r:ECHOES]->(b) "
                        f"SET r.s_{side} = row.score "
                        f"SET r.score = {_MAX_SIDE}",
                        rows=side_rows[start:start + _BATCH],
                        v=self.v).consume()
            tx.commit()
        return len(echoes)

    def wipe_version(self) -> int:
        """Every node of this version, edges included. Returns nodes removed.

        What makes a rebuild converge to "built from scratch" rather than
        "built on top of whatever was there": books gone from Postgres, stubs,
        and edges written under old `ECHO_*` rules all go with it. Batched,
        because a version can hold more nodes than one transaction should
        carry; `CALL ... IN TRANSACTIONS` only runs in an auto-commit
        transaction, which is what `session.run` opens.
        """
        with driver().session() as session:
            summary = session.run(
                "MATCH (n {v: $v}) "
                "CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS",
                v=self.v).consume()
        return int(summary.counters.nodes_deleted)

    def replace_mind(self, snapshot: dict) -> dict:
        """Replaces the version's Concept, Claim and Author nodes (edges
        included) with the snapshot. Book, Division, Fragment and ECHOES are
        not touched, which is what makes projecting twice converge.

        Every write `MATCH`es its endpoints: an edge whose fragment or book
        is not in this version's graph is skipped, never stubbed. Returns
        nodes and edges created, by label and type."""
        counts: dict[str, int] = {}
        with driver().session() as session:
            session.run(
                "MATCH (n {v: $v}) WHERE n:Concept OR n:Claim OR n:Author "
                "CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS",
                v=self.v).consume()

            def write(name: str, rows: list, query: str, nodes: bool = False) -> None:
                created = 0
                for start in range(0, len(rows), _MIND_BATCH):
                    summary = session.run(
                        "UNWIND $rows AS row " + query,
                        rows=rows[start:start + _MIND_BATCH], v=self.v).consume()
                    created += (summary.counters.nodes_created if nodes
                                else summary.counters.relationships_created)
                counts[name] = counts.get(name, 0) + created

            write("Concept", snapshot["concepts"],
                  "CREATE (:Concept {v: $v, id: row.id, key: row.key, "
                  "label_en: row.label_en, label_pt: row.label_pt, "
                  "aliases: row.aliases})", nodes=True)
            write("Author", snapshot["authors"],
                  "CREATE (:Author {v: $v, key: row.key, name: row.name})", nodes=True)
            write("Claim", snapshot["claims"],
                  "CREATE (:Claim {v: $v, id: row.id, text_pt: row.text_pt, "
                  "stance: row.stance, speaker: row.speaker, "
                  "speaker_name: row.speaker_name, quote: row.quote})", nodes=True)
            for kind in ("broader", "related"):
                write(kind.upper(),
                      [r for r in snapshot["concept_links"] if r["kind"] == kind],
                      "MATCH (a:Concept {v: $v, id: row.a}) "
                      "MATCH (b:Concept {v: $v, id: row.b}) "
                      f"CREATE (a)-[:{kind.upper()}]->(b)")
            write("WROTE", snapshot["wrote"],
                  "MATCH (a:Author {v: $v, key: row.author_key}) "
                  "MATCH (b:Book {v: $v, id: row.book_id}) CREATE (a)-[:WROTE]->(b)")
            write("STATES", snapshot["claims"],
                  "MATCH (f:Fragment {v: $v, key: row.fragment_key}) "
                  "MATCH (c:Claim {v: $v, id: row.id}) CREATE (f)-[:STATES]->(c)")
            write("DISCUSSES", snapshot["discusses"],
                  "MATCH (f:Fragment {v: $v, key: row.fragment_key}) "
                  "MATCH (c:Concept {v: $v, id: row.concept_id}) "
                  "CREATE (f)-[:DISCUSSES {quote: row.quote}]->(c)")
            write("ABOUT", snapshot["about"],
                  "MATCH (c:Claim {v: $v, id: row.claim_id}) "
                  "MATCH (k:Concept {v: $v, id: row.concept_id}) "
                  "CREATE (c)-[:ABOUT]->(k)")
            write("SPOKEN_BY", snapshot["spoken_by"],
                  "MATCH (c:Claim {v: $v, id: row.claim_id}) "
                  "MATCH (a:Author {v: $v, key: row.author_key}) "
                  "CREATE (c)-[:SPOKEN_BY]->(a)")
            for relation in RELATIONS:
                write(relation.upper(),
                      [r for r in snapshot["relations"] if r["relation"] == relation],
                      "MATCH (a:Claim {v: $v, id: row.claim_a}) "
                      "MATCH (b:Claim {v: $v, id: row.claim_b}) "
                      f"CREATE (a)-[:{relation.upper()} {{quote_a: row.quote_a, "
                      "quote_b: row.quote_b, note_pt: row.note_pt, "
                      "echo_score: row.echo_score}]->(b)")
        return counts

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
        respected it would hide half the book's echoes. `score` is the max of
        the edge's two sides (see `replace_echoes`).
        """
        with driver().session() as session:
            rows = session.run(
                "MATCH (f:Fragment {v: $v, book_id: $book_id})"
                "-[e:ECHOES]-(o:Fragment {v: $v}) "
                "RETURN f.key AS src, o.key AS dst, e.score AS score "
                "ORDER BY score DESC, src, dst LIMIT $limit",
                v=self.v, book_id=book_id, limit=limit).data()
        return [Echo(r["src"], r["dst"], float(r["score"])) for r in rows]

    def pairs_for_book(self, book_id: int, min_score: float) -> list[Echo]:
        """Every edge of the book with `score >= min_score`, no `LIMIT`: the
        candidate pairs of `RelateBook`. Read without direction, like
        `for_book`; the caller orients each pair by book id."""
        with driver().session() as session:
            rows = session.run(
                "MATCH (f:Fragment {v: $v, book_id: $book_id})"
                "-[e:ECHOES]-(o:Fragment {v: $v}) "
                "WHERE e.score >= $min_score "
                "RETURN f.key AS src, o.key AS dst, e.score AS score "
                "ORDER BY score DESC, src, dst",
                v=self.v, book_id=book_id, min_score=min_score).data()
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
