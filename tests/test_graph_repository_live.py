"""The graph repository against a real Neo4j.

Uses two synthetic book ids far outside anything Gutenberg has, so it can
create and destroy freely without touching a real book's subgraph.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.thoughts.echo import Echo
from infrastructure.persistence.neo4j.driver import available, driver
from infrastructure.persistence.neo4j.repositories.graph_repository import (
    GraphRepository,
)

BOOK_A = 999_001
BOOK_B = 999_002
VERSION = "0.0.97"
OTHER_VERSION = "0.0.98"


def _wipe(*versions: str) -> None:
    with driver().session() as session:
        for version in versions:
            session.run("MATCH (n {v: $v}) DETACH DELETE n", v=version).consume()


def _repo_or_skip() -> GraphRepository:
    ok, detail = available()
    if not ok:
        pytest.skip(f"no Neo4j: {detail}")
    return GraphRepository(VERSION)


@pytest.fixture
def repo():
    repository = _repo_or_skip()
    repository.apply_constraints()
    _wipe(VERSION, OTHER_VERSION)
    yield repository
    _wipe(VERSION, OTHER_VERSION)


def _fragments(book_id: int) -> list[dict]:
    return [
        {"key": f"{book_id}:1.p1", "book_id": book_id, "path": "1.p1",
         "division_path": "1", "division_title": "Chapter One",
         "role": "content", "global_order": 1, "word_count": 120},
        {"key": f"{book_id}:1.p2", "book_id": book_id, "path": "1.p2",
         "division_path": "1", "division_title": "Chapter One",
         "role": "content", "global_order": 2, "word_count": 200},
    ]


def _book(book_id: int) -> dict:
    return {"id": book_id, "title": f"Book {book_id}", "language": "en",
            "year": 1800}


def test_structure_is_idempotent(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    counts = repo.counts()
    assert counts["fragments"] >= 2
    # Two upserts of the same book must not double its fragments.
    assert repo.fragment_count(BOOK_A) == 2


def test_replace_echoes_is_destructive_within_the_book(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))

    first = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.91),
             Echo(f"{BOOK_A}:1.p2", f"{BOOK_B}:1.p2", 0.88)]
    repo.replace_echoes(BOOK_A, first)
    assert len(repo.for_book(BOOK_A, limit=10)) == 2

    second = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p2", 0.95)]
    repo.replace_echoes(BOOK_A, second)
    edges = repo.for_book(BOOK_A, limit=10)
    assert len(edges) == 1
    assert edges[0].dst_key == f"{BOOK_B}:1.p2"


def test_edge_is_readable_from_either_side(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.replace_echoes(BOOK_A, [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.9)])
    assert len(repo.for_book(BOOK_B, limit=10)) == 1


def test_delete_for_book_removes_its_fragments_and_edges(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.replace_echoes(BOOK_A, [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.9)])
    repo.delete_for_book(BOOK_A)
    assert repo.fragment_count(BOOK_A) == 0
    assert repo.for_book(BOOK_B, limit=10) == []


def test_two_versions_do_not_mix(repo):
    other = GraphRepository(OTHER_VERSION)
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    other.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.delete_for_book(BOOK_A)
    assert repo.fragment_count(BOOK_A) == 0
    assert other.fragment_count(BOOK_A) == 2


def test_echoes_of_an_unlinked_book_are_empty(repo):
    assert repo.for_book(999_999) == []


def test_removing_a_book_takes_the_other_ends_edges(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.replace_echoes(BOOK_A, [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.9)])
    repo.delete_for_book(BOOK_B)
    assert repo.for_book(BOOK_A, limit=10) == []


def test_echo_stubs_stay_inside_their_version(repo):
    other = GraphRepository(OTHER_VERSION)
    other.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.replace_echoes(BOOK_A, [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.9)])
    assert other.for_book(BOOK_B, limit=10) == []
    assert other.counts()["echoes"] == 0
