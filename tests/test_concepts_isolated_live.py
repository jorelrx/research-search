"""ConceptReader and AnnotationRepository against a real Postgres that may be
written: the throwaway acervo (`ACERVO_VERSION=0.0.98`, `tools/test_instance.py
up`). Against any other version every test here skips (`isolated_instance`)."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.anchor import concept_key
from domain.annotation.drafts import ClaimDraft, ConceptDraft
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.annotation_repository import (
    AnnotationRepository,
)
from infrastructure.persistence.postgres.repositories.concept_reader import ConceptReader

BOOK_A, BOOK_B = 990_021, 990_022
DURATION = "ZZ Test Duration 990021"
REAL = "ZZ Test Real Duration 990021"
PT_LABEL = "ZZ Teste Duração 990021"


def _wipe() -> None:
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = ANY(%s)", ([BOOK_A, BOOK_B],))
        connection.execute("DELETE FROM concept WHERE key LIKE 'zz test% 990021'")
        connection.execute("DELETE FROM concept_merge WHERE key LIKE 'zz test% 990021'")


def _books() -> None:
    with connect() as connection:
        for book_id in (BOOK_A, BOOK_B):
            connection.execute(
                "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))


def _id(label: str) -> int:
    with connect() as connection:
        return connection.execute("SELECT id FROM concept WHERE key = %s",
                                  (concept_key(label),)).fetchone()[0]


@pytest.fixture
def blank(isolated_instance):
    _wipe()
    _books()
    yield
    _wipe()


@pytest.fixture
def synthetic(blank):
    repo = AnnotationRepository()
    for book_id, label, pt, aliases in (
            (BOOK_A, DURATION, PT_LABEL, ("zz test procrastinação 990021",)),
            (BOOK_B, REAL, "", ())):
        run = repo.start_run(book_id, "p", "m", "v1", 1)
        repo.save_fragment(run, book_id, "1.p1", "sha",
                           [ConceptDraft(label, pt, aliases, "q one two")],
                           [ClaimDraft("t", "asserts", "author", "", "q one two", (label,))])
    ids = {label: _id(label) for label in (DURATION, REAL)}
    repo.merge(ids[REAL], ids[DURATION], "vector", 0.95)
    return ids


def test_search_matches_alias_and_merged_label(synthetic) -> None:
    reader = ConceptReader()
    keep = synthetic[DURATION]
    for q in ("zz test procrastinação 990021", REAL, "zz test dur"):
        found = [h.concept_id for h in reader.lexical(concept_key(q), 20)]
        assert found[:1] == [keep], q
    fields = reader.concepts([keep])[keep]
    assert fields["books"] == 2 and fields["claims"] == 2


def test_merged_id_resolves_to_the_survivor(synthetic) -> None:
    reader = ConceptReader()
    assert reader.canonical(synthetic[REAL]) == synthetic[DURATION]
    assert reader.canonical(synthetic[DURATION]) == synthetic[DURATION]
    assert reader.canonical(-1) is None
    assert reader.canonical_many([synthetic[REAL], synthetic[DURATION], -1]) == {
        synthetic[REAL]: synthetic[DURATION], synthetic[DURATION]: synthetic[DURATION]}


def test_label_pt_key_is_written_on_annotation(blank) -> None:
    repo = AnnotationRepository()
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    repo.save_fragment(run, BOOK_A, "1.p1", "sha",
                       [ConceptDraft(DURATION, PT_LABEL, (), "q one two")], [])
    # second path: the label already exists with an empty label_pt
    other = "ZZ Test Habit 990021"
    repo.save_fragment(run, BOOK_A, "1.p2", "sha",
                       [ConceptDraft(other, "", (), "q one two")], [])
    repo.save_fragment(run, BOOK_A, "1.p3", "sha",
                       [ConceptDraft(other, "ZZ Teste Hábito 990021", (), "q one two")], [])
    with connect() as connection:
        rows = dict(connection.execute(
            "SELECT key, label_pt_key FROM concept WHERE key = ANY(%s)",
            ([concept_key(DURATION), concept_key(other)],)).fetchall())
    assert rows[concept_key(DURATION)] == concept_key(PT_LABEL)
    assert rows[concept_key(other)] == concept_key("ZZ Teste Hábito 990021")


def test_label_pt_key_follows_a_merged_label(blank) -> None:
    repo = AnnotationRepository()
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    repo.save_fragment(run, BOOK_A, "1.p1", "sha",
                       [ConceptDraft(DURATION, "", (), "q one two"),
                        ConceptDraft(REAL, "", (), "q one two")], [])
    repo.merge(_id(REAL), _id(DURATION), "vector", 0.95)
    repo.save_fragment(run, BOOK_A, "1.p2", "sha",
                       [ConceptDraft(REAL, PT_LABEL, (), "q one two")], [])
    with connect() as connection:
        stored = connection.execute("SELECT label_pt_key FROM concept WHERE key = %s",
                                    (concept_key(DURATION),)).fetchone()[0]
    assert stored == concept_key(PT_LABEL)


def test_backfill_fills_only_missing_keys(synthetic) -> None:
    with connect() as connection:
        connection.execute("UPDATE concept SET label_pt_key = NULL WHERE id = %s",
                           (synthetic[DURATION],))
    assert AnnotationRepository().backfill_label_pt_keys() >= 1
    with connect() as connection:
        stored = connection.execute("SELECT label_pt_key FROM concept WHERE id = %s",
                                    (synthetic[DURATION],)).fetchone()[0]
    assert stored == concept_key(PT_LABEL)
    assert AnnotationRepository().backfill_label_pt_keys() == 0


def test_label_pt_matches_exactly(synthetic) -> None:
    hit = ConceptReader().lexical(concept_key("zz teste duracao 990021"), 5)[0]
    assert (hit.concept_id, hit.match, hit.score) == (synthetic[DURATION], "label", 1.0)


def test_exact_label_beats_alias_of_another(blank) -> None:
    repo = AnnotationRepository()
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    a, b = "ZZ Test Alpha 990021", "ZZ Test Beta 990021"
    # A has an alias equal to B's label_pt; A is in more books (would win a tie)
    repo.save_fragment(run, BOOK_A, "1.p1", "sha",
                       [ConceptDraft(a, "", ("zz test vontade 990021",), "q one two")], [])
    run_b = repo.start_run(BOOK_B, "p", "m", "v1", 1)
    repo.save_fragment(run_b, BOOK_B, "1.p1", "sha",
                       [ConceptDraft(a, "", (), "q one two")], [])
    repo.save_fragment(run_b, BOOK_B, "1.p2", "sha",
                       [ConceptDraft(b, "ZZ Test Vontade 990021", (), "q one two")], [])
    hits = ConceptReader().lexical(concept_key("zz test vontade 990021"), 5)
    assert [h.concept_id for h in hits[:2]] == [_id(b), _id(a)]
    assert [h.match for h in hits[:2]] == ["label", "alias"]


class _Counting:
    """A connection proxy that counts `execute` calls."""

    def __init__(self, connection, counter: list) -> None:
        self._connection = connection
        self._counter = counter

    def execute(self, *args, **kwargs):
        self._counter.append(args[0])
        return self._connection.execute(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._connection, name)


@pytest.fixture
def count_queries(monkeypatch):
    from contextlib import contextmanager

    from infrastructure.persistence.postgres.repositories import concept_reader

    executed: list = []
    real = concept_reader.connect

    @contextmanager
    def counting():
        with real() as connection:
            yield _Counting(connection, executed)

    monkeypatch.setattr(concept_reader, "connect", counting)
    return executed


def test_claims_for_groups_by_fragment_in_one_query(blank, count_queries) -> None:
    repo = AnnotationRepository()
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    first, second = "ZZ Test Alpha 990021", "ZZ Test Beta 990021"
    repo.save_fragment(run, BOOK_A, "1.p1", "sha",
                       [ConceptDraft(first, "zz alfa", (), "q one two"),
                        ConceptDraft(second, "zz beta", (), "q one two")],
                       [ClaimDraft("com conceitos", "asserts", "author", "", "q one two",
                                   (first, second)),
                        ClaimDraft("sem conceito", "reports", "quoted", "Zeno",
                                   "q one two", ())])
    count_queries.clear()
    found = ConceptReader().claims_for([(BOOK_A, "1.p1"), (BOOK_A, "1.p2")])
    assert len(count_queries) == 1
    assert list(found) == [(BOOK_A, "1.p1")]
    claims = found[(BOOK_A, "1.p1")]
    assert [c["text_pt"] for c in claims] == ["com conceitos", "sem conceito"]
    assert claims[0]["id"] < claims[1]["id"]
    assert [c["id"] for c in claims[0]["concepts"]] == sorted([_id(first), _id(second)])
    assert claims[0]["concepts"][0]["label_en"] in (first, second)
    assert claims[1]["concepts"] == []
    assert claims[1]["speaker_name"] == "Zeno"
