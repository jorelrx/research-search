"""BookStructure + Fragment[] -> Neo4j. Layer 1: structural, deterministic, no LLM."""
from __future__ import annotations

from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure, Division
from infrastructure.persistence.legacy_names import graph_label as L
from infrastructure.persistence.legacy_names import graph_property as P
from infrastructure.persistence.legacy_names import graph_relationship as R
from infrastructure.persistence.neo4j.driver import driver


def _store_book_authors_subjects(tx, book: BookStructure) -> None:
    tx.run(
        f"MERGE (l:{L('Book')} {{{P('id')}: $id}}) "
        f"SET l.{P('title')} = $title, l.{P('work_key')} = $work_key, "
        f"    l.{P('year')} = $year, l.{P('languages')} = $languages",
        id=book.id, title=book.title, work_key=_work_key_of(book),
        year=book.publication_year, languages=book.languages,
    )
    for person in book.authors:
        tx.run(
            f"MERGE (a:{L('Author')} {{{P('slug')}: $slug}}) "
            f"SET a.{P('name')} = $name, a.{P('birth_year')} = $birth, "
            f"    a.{P('death_year')} = $death "
            f"WITH a MATCH (l:{L('Book')} {{{P('id')}: $id}}) "
            f"MERGE (a)-[:{R('WROTE')}]->(l)",
            slug=_slug(person.name), name=person.name,
            birth=person.birth_year, death=person.death_year, id=book.id,
        )
    for person in book.translators:
        tx.run(
            f"MERGE (a:{L('Author')} {{{P('slug')}: $slug}}) "
            f"SET a.{P('name')} = $name, a.{P('birth_year')} = $birth, "
            f"    a.{P('death_year')} = $death "
            f"WITH a MATCH (l:{L('Book')} {{{P('id')}: $id}}) "
            f"MERGE (a)-[:{R('TRANSLATED')}]->(l)",
            slug=_slug(person.name), name=person.name,
            birth=person.birth_year, death=person.death_year, id=book.id,
        )
    for subject in book.subjects:
        tx.run(
            f"MERGE (s:{L('Subject')} {{{P('name')}: $name}}) "
            f"WITH s MATCH (l:{L('Book')} {{{P('id')}: $id}}) "
            f"MERGE (l)-[:{R('ABOUT')}]->(s)",
            name=subject, id=book.id,
        )


def _store_divisions(tx, book: BookStructure) -> None:
    def descend(division: Division, parent: Division | None) -> None:
        key = f"{book.id}:{division.path}"
        tx.run(
            f"MERGE (d:{L('Division')} {{{P('key')}: $key}}) "
            f"SET d.{P('book_id')} = $book_id, d.{P('path')} = $path, "
            f"    d.{P('title')} = $title, d.{P('type')} = $type, "
            f"    d.{P('role')} = $role, d.{P('depth')} = $depth",
            key=key, book_id=book.id, path=division.path,
            title=division.title or division.label, type=division.type,
            role=division.role, depth=division.depth,
        )
        if parent is None:
            tx.run(
                f"MATCH (l:{L('Book')} {{{P('id')}: $id}}), (d:{L('Division')} {{{P('key')}: $key}}) "
                f"MERGE (l)-[:{R('HAS_DIVISION')}]->(d)",
                id=book.id, key=key,
            )
        else:
            tx.run(
                f"MATCH (p:{L('Division')} {{{P('key')}: $parent}}), "
                f"(d:{L('Division')} {{{P('key')}: $key}}) "
                f"MERGE (p)-[:{R('HAS_CHILD')}]->(d)",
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
            f"MERGE (f:{L('Fragment')} {{{P('key')}: $key}}) "
            f"SET f.{P('book_id')} = $book_id, f.{P('path')} = $path, "
            f"    f.{P('global_order')} = $global_order "
            f"WITH f MATCH (d:{L('Division')} {{{P('key')}: $division_key}}) "
            f"MERGE (d)-[:{R('CONTAINS')}]->(f)",
            key=fragment.key, book_id=fragment.book_id,
            path=fragment.path, global_order=fragment.global_order,
            division_key=f"{fragment.book_id}:{fragment.division_path}",
        )
        if previous is not None:
            tx.run(
                f"MATCH (a:{L('Fragment')} {{{P('key')}: $previous}}), "
                f"(b:{L('Fragment')} {{{P('key')}: $current}}) "
                f"MERGE (a)-[:{R('NEXT')}]->(b)",
                previous=previous, current=fragment.key,
            )
        previous = fragment.key


def _store_notes(tx, book: BookStructure) -> None:
    for note in book.footnotes:
        note_id = note.id or note.anchor or note.path
        key = f"{book.id}:{note_id}"
        tx.run(
            f"MERGE (n:{L('Note')} {{{P('key')}: $key}}) SET n.{P('label')} = $label",
            key=key, label=note.label,
        )
        for reference_path in note.references:
            tx.run(
                f"MATCH (f:{L('Fragment')} {{{P('key')}: $fragment_key}}) "
                f"MERGE (n:{L('Note')} {{{P('key')}: $note_key}}) "
                f"MERGE (f)-[:{R('CITES')}]->(n)",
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

    def store_structure(self, book: BookStructure, fragments: list[Fragment]) -> None:
        """MERGE on everything — reingesting never duplicates a node or relationship.

        Deletes the book's Division/Fragment before writing (see `delete_for_book`).
        Without this, a reparse that changes division `path`s (has happened for
        real, on books reingested after a heuristic adjustment) would leave nodes
        orphaned from the previous parse — MERGE creates/updates by the new key,
        but never deletes the old one. Mirrors the same pattern as
        `StoreVectors`/`FragmentVectorRepository`.
        """
        self.delete_for_book(book.id)
        with driver().session() as session:
            session.execute_write(_store_book_authors_subjects, book)
            session.execute_write(_store_divisions, book)
            session.execute_write(_store_fragments, fragments)
            session.execute_write(_store_notes, book)

    def delete_for_book(self, book_id: int) -> None:
        """Deletes Book/Division/Fragment/Note for the book. Author/Subject survive
        if another book still references them (never deleted here)."""
        with driver().session() as session:
            session.run(
                f"MATCH (f:{L('Fragment')} {{{P('book_id')}: $id}}) DETACH DELETE f", id=book_id)
            session.run(
                f"MATCH (d:{L('Division')} {{{P('book_id')}: $id}}) DETACH DELETE d", id=book_id)
            session.run(
                f"MATCH (n:{L('Note')}) WHERE n.{P('key')} STARTS WITH $prefix DETACH DELETE n",
                prefix=f"{book_id}:",
            )
            session.run(f"MATCH (l:{L('Book')} {{{P('id')}: $id}}) DETACH DELETE l", id=book_id)
