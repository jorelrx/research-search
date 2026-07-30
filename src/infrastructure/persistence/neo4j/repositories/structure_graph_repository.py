"""BookStructure + Fragment[] -> Neo4j. Layer 1: structural, deterministic, no LLM."""
from __future__ import annotations

from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure, Division
from infrastructure.persistence.neo4j.driver import driver
from shared.contracts.progress import NullProgress, ProgressReporter


def _store_book_authors_subjects(tx, book: BookStructure) -> None:
    tx.run(
        f"MERGE (l:Book {{id: $id}}) "
        f"SET l.title = $title, l.work_key = $work_key, "
        f"    l.year = $year, l.languages = $languages",
        id=book.id, title=book.title, work_key=_work_key_of(book),
        year=book.publication_year, languages=book.languages,
    )
    for person in book.authors:
        tx.run(
            f"MERGE (a:Author {{slug: $slug}}) "
            f"SET a.name = $name, a.birth_year = $birth, "
            f"    a.death_year = $death "
            f"WITH a MATCH (l:Book {{id: $id}}) "
            f"MERGE (a)-[:WROTE]->(l)",
            slug=_slug(person.name), name=person.name,
            birth=person.birth_year, death=person.death_year, id=book.id,
        )
    for person in book.translators:
        tx.run(
            f"MERGE (a:Author {{slug: $slug}}) "
            f"SET a.name = $name, a.birth_year = $birth, "
            f"    a.death_year = $death "
            f"WITH a MATCH (l:Book {{id: $id}}) "
            f"MERGE (a)-[:TRANSLATED]->(l)",
            slug=_slug(person.name), name=person.name,
            birth=person.birth_year, death=person.death_year, id=book.id,
        )
    for subject in book.subjects:
        tx.run(
            f"MERGE (s:Subject {{name: $name}}) "
            f"WITH s MATCH (l:Book {{id: $id}}) "
            f"MERGE (l)-[:ABOUT]->(s)",
            name=subject, id=book.id,
        )


def _store_divisions(tx, book: BookStructure) -> None:
    def descend(division: Division, parent: Division | None) -> None:
        key = f"{book.id}:{division.path}"
        tx.run(
            f"MERGE (d:Division {{key: $key}}) "
            f"SET d.book_id = $book_id, d.path = $path, "
            f"    d.title = $title, d.type = $type, "
            f"    d.role = $role, d.depth = $depth",
            key=key, book_id=book.id, path=division.path,
            title=division.title or division.label, type=division.type,
            role=division.role, depth=division.depth,
        )
        if parent is None:
            tx.run(
                f"MATCH (l:Book {{id: $id}}), (d:Division {{key: $key}}) "
                f"MERGE (l)-[:HAS_DIVISION]->(d)",
                id=book.id, key=key,
            )
        else:
            tx.run(
                f"MATCH (p:Division {{key: $parent}}), "
                f"(d:Division {{key: $key}}) "
                f"MERGE (p)-[:HAS_CHILD]->(d)",
                parent=f"{book.id}:{parent.path}", key=key,
            )
        for child in division.divisions:
            descend(child, division)

    for root in book.divisions:
        descend(root, None)


def _store_fragments(tx, fragments: list[Fragment]) -> None:
    previous: str | None = None
    for fragment in fragments:
        tx.run(
            f"MERGE (f:Fragment {{key: $key}}) "
            f"SET f.book_id = $book_id, f.path = $path, "
            f"    f.global_order = $global_order "
            f"WITH f MATCH (d:Division {{key: $division_key}}) "
            f"MERGE (d)-[:CONTAINS]->(f)",
            key=fragment.key, book_id=fragment.book_id,
            path=fragment.path, global_order=fragment.global_order,
            division_key=f"{fragment.book_id}:{fragment.division_path}",
        )
        if previous is not None:
            tx.run(
                f"MATCH (a:Fragment {{key: $previous}}), "
                f"(b:Fragment {{key: $current}}) "
                f"MERGE (a)-[:NEXT]->(b)",
                previous=previous, current=fragment.key,
            )
        previous = fragment.key


def _store_notes(tx, book: BookStructure) -> None:
    for note in book.footnotes:
        note_id = note.id or note.anchor or note.path
        key = f"{book.id}:{note_id}"
        tx.run(
            f"MERGE (n:Note {{key: $key}}) SET n.label = $label",
            key=key, label=note.label,
        )
        for reference_path in note.references:
            tx.run(
                f"MATCH (f:Fragment {{key: $fragment_key}}) "
                f"MERGE (n:Note {{key: $note_key}}) "
                f"MERGE (f)-[:CITES]->(n)",
                fragment_key=f"{book.id}:{reference_path}", note_key=key,
            )


def _work_key_of(book: BookStructure) -> str:
    author = _slug(book.authors[0].name) if book.authors else "anonymous"
    return f"{_slug(book.title)}|{author}"


def _slug(text: str) -> str:
    from shared.utils.text import slug
    return slug(text)


class StructureGraphRepository:
    """Implements domain.graph.ports.GraphWriter."""

    def __init__(self, progress: ProgressReporter | None = None) -> None:
        # The five writes below are the only sub-steps this stage has.
        self.progress = progress or NullProgress()

    def store_structure(self, book: BookStructure, fragments: list[Fragment]) -> None:
        """MERGE on everything — reingesting never duplicates a node or relationship.

        Deletes the book's Division/Fragment before writing (see `delete_for_book`).
        Without this, a reparse that changes division `path`s (has happened for
        real, on books reingested after a heuristic adjustment) would leave nodes
        orphaned from the previous parse — MERGE creates/updates by the new key,
        but never deletes the old one. Mirrors the same pattern as
        `StoreVectors`/`FragmentVectorRepository`.
        """
        self.progress.set_total(5)
        with driver().session() as session:
            for label, write in (
                ("clearing the previous graph", lambda _: self.delete_for_book(book.id)),
                ("book, authors and subjects", lambda s: s.execute_write(
                    _store_book_authors_subjects, book)),
                ("divisions", lambda s: s.execute_write(_store_divisions, book)),
                (f"{len(fragments)} fragments", lambda s: s.execute_write(
                    _store_fragments, fragments)),
                ("notes", lambda s: s.execute_write(_store_notes, book)),
            ):
                self.progress.detail(f"writing {label}")
                write(session)
                self.progress.advance()

    def delete_for_book(self, book_id: int) -> None:
        """Deletes Book/Division/Fragment/Note for the book. Author/Subject survive
        if another book still references them (never deleted here)."""
        with driver().session() as session:
            session.run(
                f"MATCH (f:Fragment {{book_id: $id}}) DETACH DELETE f", id=book_id)
            session.run(
                f"MATCH (d:Division {{book_id: $id}}) DETACH DELETE d", id=book_id)
            session.run(
                f"MATCH (n:Note) WHERE n.key STARTS WITH $prefix DETACH DELETE n",
                prefix=f"{book_id}:",
            )
            session.run(f"MATCH (l:Book {{id: $id}}) DETACH DELETE l", id=book_id)
