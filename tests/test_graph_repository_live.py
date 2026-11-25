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


# --- Order independence: the graph is the union of both books' hits --------

def _edges(version: str) -> list[tuple]:
    """Every ECHOES edge of a version, with both per-side scores."""
    with driver().session() as session:
        rows = session.run(
            "MATCH (a:Fragment {v: $v})-[e:ECHOES]->(b:Fragment {v: $v}) "
            "RETURN a.key AS src, b.key AS dst, e.score AS score, "
            "       e.s_src AS s_src, e.s_dst AS s_dst",
            v=version).data()
    return sorted((r["src"], r["dst"], r["score"], r["s_src"], r["s_dst"])
                  for r in rows)


# Edges are oriented by the lower book id, so A is always the src end.
_A_HITS = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.90),
           Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p2", 0.80)]
_B_HITS = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.85),
           Echo(f"{BOOK_A}:1.p2", f"{BOOK_B}:1.p2", 0.70)]
_UNION = [
    (f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.90, 0.90, 0.85),
    (f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p2", 0.80, 0.80, None),
    (f"{BOOK_A}:1.p2", f"{BOOK_B}:1.p2", 0.70, None, 0.70),
]


def _structure(repo) -> None:
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))


def test_link_order_does_not_change_the_graph(repo):
    _structure(repo)
    repo.replace_echoes(BOOK_A, _A_HITS)
    repo.replace_echoes(BOOK_B, _B_HITS)
    a_then_b = _edges(VERSION)

    _wipe(VERSION)
    _structure(repo)
    repo.replace_echoes(BOOK_B, _B_HITS)
    repo.replace_echoes(BOOK_A, _A_HITS)
    b_then_a = _edges(VERSION)

    assert a_then_b == b_then_a == _UNION


def test_relinking_one_book_keeps_the_pairs_only_the_other_found(repo):
    _structure(repo)
    repo.replace_echoes(BOOK_A, _A_HITS)
    repo.replace_echoes(BOOK_B, _B_HITS)
    repo.replace_echoes(BOOK_A, _A_HITS)
    assert _edges(VERSION) == _UNION

    # A finds nothing now: only B's side survives, at B's scores.
    repo.replace_echoes(BOOK_A, [])
    assert _edges(VERSION) == [
        (f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.85, None, 0.85),
        (f"{BOOK_A}:1.p2", f"{BOOK_B}:1.p2", 0.70, None, 0.70),
    ]
    scores = {(e.src_key, e.dst_key): e.score
              for e in repo.for_book(BOOK_A, limit=10)}
    assert scores == {(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1"): 0.85,
                      (f"{BOOK_A}:1.p2", f"{BOOK_B}:1.p2"): 0.70}


def test_for_book_reports_the_max_of_both_sides(repo):
    _structure(repo)
    repo.replace_echoes(BOOK_A, _A_HITS)
    repo.replace_echoes(BOOK_B, _B_HITS)
    best = max(repo.for_book(BOOK_B, limit=10), key=lambda e: e.score)
    assert round(best.score, 5) == 0.90


# --- Re-chunk prune and version wipe -----------------------------------------

def test_upsert_structure_prunes_fragments_and_divisions_gone_from_postgres(repo):
    rechunked = [dict(_fragments(BOOK_A)[0], division_path="2",
                      key=f"{BOOK_A}:2.p1", path="2.p1")]
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.replace_echoes(BOOK_A, _A_HITS)

    repo.upsert_structure(_book(BOOK_A), rechunked)

    with driver().session() as session:
        keys = {r["k"] for r in session.run(
            "MATCH (f:Fragment {v: $v, book_id: $b}) RETURN f.key AS k",
            v=VERSION, b=BOOK_A)}
        paths = {r["p"] for r in session.run(
            "MATCH (d:Division {v: $v, book_id: $b}) RETURN d.path AS p",
            v=VERSION, b=BOOK_A)}
    assert keys == {f"{BOOK_A}:2.p1"}
    assert paths == {"2"}
    # The stale fragments took their edges with them.
    assert repo.for_book(BOOK_B, limit=10) == []
    assert repo.fragment_count(BOOK_B) == 2


def test_wipe_version_empties_only_its_own_version(repo):
    other = GraphRepository(OTHER_VERSION)
    _structure(repo)
    repo.replace_echoes(BOOK_A, _A_HITS)
    other.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))

    removed = repo.wipe_version()

    with driver().session() as session:
        left = session.run("MATCH (n {v: $v}) RETURN count(n) AS n",
                           v=VERSION).single()["n"]
    assert left == 0
    # 2 books + 2 divisions + 4 fragments.
    assert removed == 8
    assert other.fragment_count(BOOK_A) == 2
    assert repo.wipe_version() == 0


def test_pairs_for_book_has_no_limit(repo):
    many = [{"key": f"{BOOK_B}:2.p{i}", "book_id": BOOK_B, "path": f"2.p{i}",
             "division_path": "2", "division_title": "Two", "role": "content",
             "global_order": i, "word_count": 100} for i in range(130)]
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), many)
    echoes = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:2.p{i}", 0.66 if i < 120 else 0.6)
              for i in range(130)]
    repo.replace_echoes(BOOK_A, echoes)
    assert len(repo.pairs_for_book(BOOK_A, 0.65)) == 120
    assert len(repo.pairs_for_book(BOOK_B, 0.65)) == 120
