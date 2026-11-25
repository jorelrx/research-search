"""AnnotationRepository against the real Postgres, on synthetic books only."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.drafts import ClaimDraft, ConceptDraft
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.annotation_repository import (
    AnnotationRepository,
)

BOOK_A, BOOK_B = 990_001, 990_002
TEST_PLAIN = "zz test free will 990001"
TEST_HYPHEN = "ZZ-Test Free-Will 990001"
TEST_OTHER = "zz test determinism 990001"


def _wipe() -> None:
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = ANY(%s)", ([BOOK_A, BOOK_B],))
        # Only concepts carrying the test marker: `concept` is global.
        connection.execute("DELETE FROM concept WHERE key LIKE 'zz test % 990001'")
        connection.execute("DELETE FROM concept_merge WHERE key LIKE 'zz test % 990001'")
        connection.execute("DELETE FROM concept_judgement WHERE a_key LIKE 'zz test % 990001'")


@pytest.fixture
def repo():
    _wipe()
    with connect() as connection:
        for book_id in (BOOK_A, BOOK_B):
            connection.execute(
                "INSERT INTO book (id, work_key, title) VALUES (%s,%s,%s)",
                (book_id, f"synthetic-{book_id}", f"Synthetic {book_id}"))
    yield AnnotationRepository()
    _wipe()


def _count(table: str, book_id: int) -> int:
    with connect() as connection:
        return connection.execute(
            f"SELECT count(*) FROM {table} WHERE book_id = %s", (book_id,)).fetchone()[0]


def _claim(text: str, concepts=(TEST_PLAIN,)) -> ClaimDraft:
    return ClaimDraft(text, "asserts", "author", "", "a literal quote here", tuple(concepts))


def test_concept_resolves_across_books_by_normalised_label(repo) -> None:
    run_a = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    run_b = repo.start_run(BOOK_B, "p", "m", "v1", 1)
    repo.save_fragment(run_a, BOOK_A, "1.p1", "sha", [
        ConceptDraft(TEST_PLAIN, "livre-arbítrio", ("arbítrio livre",), "q one two")], [])
    repo.save_fragment(run_b, BOOK_B, "1.p1", "sha", [
        ConceptDraft(TEST_HYPHEN, "", ("vontade livre",), "q one two")], [])
    with connect() as connection:
        concepts = connection.execute(
            "SELECT id, label_pt FROM concept WHERE key = 'zz test free will 990001'").fetchall()
        aliases = {r[0] for r in connection.execute(
            "SELECT alias FROM concept_alias WHERE concept_id = %s",
            (concepts[0][0],)).fetchall()}
        links = connection.execute(
            "SELECT count(*) FROM fragment_concept WHERE concept_id = %s",
            (concepts[0][0],)).fetchone()[0]
    assert len(concepts) == 1 and concepts[0][1] == "livre-arbítrio"
    assert links == 2
    assert aliases == {"arbítrio livre", "vontade livre"}


def test_save_fragment_replaces_previous_annotation(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    concept = ConceptDraft(TEST_PLAIN, "livre-arbítrio", (), "q one two")
    repo.save_fragment(run, BOOK_A, "1.p1", "sha1", [concept], [_claim("first")])
    repo.save_fragment(run, BOOK_A, "1.p1", "sha2", [concept], [_claim("second")])
    summary = repo.summary(BOOK_A)
    assert [c["text_pt"] for c in summary["claims"]] == ["second"]
    assert summary["claims"][0]["concepts"] == [TEST_PLAIN]
    assert repo.done(BOOK_A, "v1") == {"1.p1": "sha2"}
    assert repo.done(BOOK_A, "v2") == {}


def test_prune_drops_vanished_and_changed(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 3)
    other = repo.start_run(BOOK_B, "p", "m", "v1", 1)
    for path in ("1.p1", "1.p2", "1.p3"):
        repo.save_fragment(run, BOOK_A, path, "sha1", [], [_claim(path, ())])
    repo.save_fragment(other, BOOK_B, "1.p2", "sha1", [], [_claim("b", ())])
    removed = repo.prune(BOOK_A, {"1.p1": "sha1", "1.p3": "changed"})
    assert removed == 2
    assert repo.done(BOOK_A, "v1") == {"1.p1": "sha1"}
    assert _count("claim", BOOK_A) == 1
    assert repo.done(BOOK_B, "v1") == {"1.p2": "sha1"}


def test_delete_book_cascades(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    repo.save_fragment(run, BOOK_A, "1.p1", "sha", [
        ConceptDraft(TEST_OTHER, "determinismo", (), "q one two")],
        [_claim("x", (TEST_OTHER,))])
    repo.mark_failed(run, BOOK_A, "1.p2", "sha", "boom")
    repo.finish_run(run, "partial", {"fragments_done": 1, "fragments_failed": 1,
                                     "concepts_kept": 1, "claims_kept": 1,
                                     "quotes_rejected": 0})
    assert repo.summary(BOOK_A)["fragments"] == {"ok": 1, "error": 1}
    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = %s", (BOOK_A,))
        remaining = connection.execute(
            "SELECT count(*) FROM concept WHERE key = 'zz test determinism 990001'").fetchone()[0]
    for table in ("annotation_run", "fragment_annotation", "fragment_concept", "claim"):
        assert _count(table, BOOK_A) == 0, table
    assert remaining == 1


def test_unknown_run_id_raises_and_saves_nothing(repo) -> None:
    with pytest.raises(ValueError, match="987654321"):
        repo.save_fragment(987_654_321, BOOK_A, "1.p1", "sha", [], [])
    with pytest.raises(ValueError, match="987654321"):
        repo.mark_failed(987_654_321, BOOK_A, "1.p1", "sha", "boom")
    assert repo.done(BOOK_A, "v1") == {}


def _run_row(run_id: int) -> tuple:
    with connect() as connection:
        return connection.execute(
            "SELECT status, finished_at IS NOT NULL, fragments_done, fragments_failed,"
            " concepts_kept, claims_kept, quotes_rejected, error"
            " FROM annotation_run WHERE id = %s", (run_id,)).fetchone()


_COUNTERS = {"fragments_done": 3, "fragments_failed": 1, "concepts_kept": 5,
             "claims_kept": 2, "quotes_rejected": 4}


def test_update_run_persists_counters_and_keeps_it_running(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 4)
    repo.update_run(run, _COUNTERS)
    assert _run_row(run) == ("running", False, 3, 1, 5, 2, 4, None)
    repo.finish_run(run, "partial", {**_COUNTERS, "fragments_done": 4})
    assert _run_row(run)[:3] == ("partial", True, 4)


def test_run_counters_are_read_strictly(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    for write in (lambda c: repo.update_run(run, c),
                  lambda c: repo.finish_run(run, "completed", c)):
        with pytest.raises(KeyError, match="claims_kept"):
            write({k: v for k, v in _COUNTERS.items() if k != "claims_kept"})


def test_start_run_closes_an_earlier_running_run_of_the_same_book(repo) -> None:
    killed = repo.start_run(BOOK_A, "p", "m", "v1", 4)
    repo.update_run(killed, _COUNTERS)
    other_book = repo.start_run(BOOK_B, "p", "m", "v1", 1)
    finished = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    repo.finish_run(finished, "completed", _COUNTERS)
    current = repo.start_run(BOOK_A, "p", "m", "v1", 1)
    status, ended, done, *_, error = _run_row(killed)
    assert (status, ended, done) == ("failed", True, 3)   # its numbers survive
    assert error == f"interrupted (superseded by run {finished})"
    assert _run_row(finished)[0] == "completed"            # untouched
    assert _run_row(other_book)[0] == "running"            # another book
    assert _run_row(current)[0] == "running"


def test_mark_failed_keeps_annotations_of_the_same_text(repo) -> None:
    run = repo.start_run(BOOK_A, "p", "m", "v1", 2)
    concept = ConceptDraft(TEST_OTHER, "determinismo", (), "q one two")
    for path in ("1.p1", "1.p2"):
        repo.save_fragment(run, BOOK_A, path, "sha1", [concept],
                           [_claim(path, (TEST_OTHER,))])
    # force=true or a prompt bump: same text, and the new attempt failed.
    repo.mark_failed(run, BOOK_A, "1.p1", "sha1", "boom")
    # the text changed and the new attempt failed: the old reading is stale.
    repo.mark_failed(run, BOOK_A, "1.p2", "sha2", "boom")
    with connect() as connection:
        claims = [r[0] for r in connection.execute(
            "SELECT path FROM claim WHERE book_id = %s ORDER BY path",
            (BOOK_A,)).fetchall()]
        concepts = [r[0] for r in connection.execute(
            "SELECT path FROM fragment_concept WHERE book_id = %s ORDER BY path",
            (BOOK_A,)).fetchall()]
    assert claims == ["1.p1"] and concepts == ["1.p1"]
    assert repo.summary(BOOK_A)["fragments"] == {"ok": 0, "error": 2}
    assert repo.done(BOOK_A, "v1") == {}   # both are retried next run


# -- concept merges (Fase 3, Task 1) ---------------------------------------

DURATION = "zz test duration 990001"
REAL_DURATION = "zz test real duration 990001"
PURE_DURATION = "zz test pure duration 990001"


def _concept_id(key: str) -> int | None:
    with connect() as connection:
        row = connection.execute("SELECT id FROM concept WHERE key = %s",
                                 (key,)).fetchone()
    return row[0] if row else None


def _annotate(repo, book_id: int, path: str, label: str, label_pt: str = "") -> None:
    run = repo.start_run(book_id, "p", "m", "v1", 1)
    repo.save_fragment(run, book_id, path, "sha", [
        ConceptDraft(label, label_pt, (), "q one two")],
        [_claim("uma afirmação", concepts=(label,))])


def test_merge_moves_rows_and_redirects_future_annotations(repo) -> None:
    _annotate(repo, BOOK_A, "1.p1", DURATION)
    _annotate(repo, BOOK_B, "1.p1", REAL_DURATION, "duração real")
    keep, drop = _concept_id(DURATION), _concept_id(REAL_DURATION)

    repo.merge(drop, keep, "vector", 0.95)

    assert _concept_id(REAL_DURATION) is None
    with connect() as connection:
        fragment_concepts = connection.execute(
            "SELECT DISTINCT concept_id FROM fragment_concept WHERE book_id = ANY(%s)",
            ([BOOK_A, BOOK_B],)).fetchall()
        claim_concepts = connection.execute(
            "SELECT DISTINCT cc.concept_id FROM claim_concept cc JOIN claim c "
            "ON c.id = cc.claim_id WHERE c.book_id = ANY(%s)",
            ([BOOK_A, BOOK_B],)).fetchall()
        aliases = {r[0] for r in connection.execute(
            "SELECT alias FROM concept_alias WHERE concept_id = %s", (keep,))}
        merged = connection.execute(
            "SELECT into_id, method FROM concept_merge WHERE key = %s",
            (REAL_DURATION,)).fetchone()
    assert fragment_concepts == [(keep,)] and claim_concepts == [(keep,)]
    assert {REAL_DURATION, "duração real"} <= aliases
    assert merged == (keep, "vector")
    assert next(c for c in repo.labels() if c.id == keep).books == 2

    _annotate(repo, BOOK_B, "1.p2", "ZZ Test Real-Duration 990001")
    assert _concept_id(REAL_DURATION) is None
    with connect() as connection:
        redirected = connection.execute(
            "SELECT concept_id FROM fragment_concept WHERE book_id = %s AND path = '1.p2'",
            (BOOK_B,)).fetchone()
    assert redirected == (keep,)


def test_merge_chain_repoints_earlier_merges(repo) -> None:
    _annotate(repo, BOOK_A, "1.p1", PURE_DURATION)
    _annotate(repo, BOOK_A, "1.p2", REAL_DURATION)
    _annotate(repo, BOOK_B, "1.p1", DURATION)
    a, b, c = (_concept_id(k) for k in (PURE_DURATION, REAL_DURATION, DURATION))

    repo.merge(a, b, "judge", 0.85, "c1")
    repo.merge(b, c, "vector", 0.93)

    with connect() as connection:
        rows = dict(connection.execute(
            "SELECT key, into_id FROM concept_merge WHERE key = ANY(%s)",
            ([PURE_DURATION, REAL_DURATION],)).fetchall())
    assert rows == {PURE_DURATION: c, REAL_DURATION: c}
    _annotate(repo, BOOK_B, "1.p2", PURE_DURATION)
    assert _concept_id(PURE_DURATION) is None
    with connect() as connection:
        assert connection.execute(
            "SELECT concept_id FROM fragment_concept WHERE book_id = %s AND path = '1.p2'",
            (BOOK_B,)).fetchone() == (c,)


def test_merge_into_itself_is_refused(repo) -> None:
    _annotate(repo, BOOK_A, "1.p1", DURATION)
    concept = _concept_id(DURATION)
    with pytest.raises(ValueError):
        repo.merge(concept, concept, "vector", 1.0)


def test_link_and_verdicts_are_idempotent(repo) -> None:
    _annotate(repo, BOOK_A, "1.p1", DURATION)
    _annotate(repo, BOOK_B, "1.p1", PURE_DURATION)
    general, specific = _concept_id(DURATION), _concept_id(PURE_DURATION)

    repo.link(general, specific, "broader")
    repo.link(general, specific, "broader")
    repo.record_verdict(PURE_DURATION, DURATION, "broader", "c1")
    repo.record_verdict(PURE_DURATION, DURATION, "broader", "c1")

    with connect() as connection:
        links = connection.execute(
            "SELECT count(*) FROM concept_link WHERE a_id = %s AND b_id = %s",
            (general, specific)).fetchone()[0]
    assert links == 1
    # Stored under sorted keys, the verdict turned to match their order.
    assert repo.judged("c1").get((DURATION, PURE_DURATION)) == (
        "narrower" if PURE_DURATION > DURATION else "broader")
    assert (DURATION, PURE_DURATION) not in repo.judged("c2")


def test_verdict_keys_sort_like_python(repo) -> None:
    # Python sorts by code point; a linguistic collation ignores the space and
    # puts "music and" after "musical and". The check must agree with Python.
    a, b = "zz test music and art 990001", "zz test musical and art 990001"
    repo.record_verdict(b, a, "same", "c1")
    assert repo.judged("c1")[(a, b)] == "same"
