"""ImprovementRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

import pytest

from domain.growth.improvements import Improvement
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.improvement_repository import (
    ImprovementRepository,
)

pytestmark = pytest.mark.live


def _clean():
    with connect() as c:
        c.execute("DELETE FROM improvement WHERE book_id >= 990000 OR gap_id IN"
                  " (SELECT id FROM gap WHERE label = 'test-growth')")
        c.execute("DELETE FROM gap WHERE label = 'test-growth'")


@pytest.fixture
def repo(isolated_instance):
    _clean()
    yield ImprovementRepository()
    _clean()


@pytest.fixture
def gap_id(repo):
    with connect() as c:
        return c.execute(
            "INSERT INTO gap (label, centroid, state) VALUES ('test-growth', '{0}', 'stuck')"
            " RETURNING id").fetchone()[0]


def test_one_improvement_per_gap(repo, gap_id):
    first = repo.add(Improvement("retrieval", "T", {"a": 1}, gap_id=gap_id))
    assert first.id and first.status == "open" and not first.drafted and first.created_at
    assert first.evidence == {"a": 1}
    assert repo.add(Improvement("other", "T2", {}, gap_id=gap_id)) is None
    assert gap_id in repo.gap_ids()
    assert repo.get(first.id) == first and repo.get(10**12) is None


def test_one_improvement_per_book_and_kind(repo):
    assert repo.add(Improvement("parsing", "B", {}, book_id=990001)) is not None
    assert repo.add(Improvement("parsing", "B2", {}, book_id=990001)) is None
    assert repo.add(Improvement("chunking", "B3", {}, book_id=990001)) is not None
    assert (990001, "parsing") in repo.book_kinds()


def test_a_draft_marks_the_row_drafted_and_records_the_writer(repo):
    row = repo.add(Improvement("parsing", "D", {}, book_id=990002))
    assert [i.id for i in repo.undrafted(50)][-1] == row.id
    done = repo.set_draft(row.id, "diag", "sug src/x.py", "p1", "codex", "m")
    assert (done.drafted, done.diagnosis, done.prompt_version, done.provider) == (
        True, "diag", "p1", "codex")
    assert done.suggestion == "sug src/x.py" and done.model == "m"
    assert row.id not in {i.id for i in repo.undrafted(50)}
    assert repo.set_draft(10**12, "d", "s", "p", "x", "m") is None


def test_a_decision_keeps_what_it_does_not_send(repo):
    row = repo.add(Improvement("parsing", "E", {}, book_id=990003))
    assert repo.decide(row.id, "accepted", None).status == "accepted"
    after = repo.decide(row.id, None, "vou aplicar")
    assert (after.status, after.note) == ("accepted", "vou aplicar")
    assert after.updated_at >= row.updated_at
    assert repo.decide(10**12, "done", None) is None


def test_list_is_newest_first_and_filters_by_status(repo):
    a = repo.add(Improvement("parsing", "L1", {}, book_id=990004))
    b = repo.add(Improvement("parsing", "L2", {}, book_id=990005))
    repo.decide(a.id, "dismissed", None)
    mine = [i.id for i in repo.list(None, 500) if i.book_id in (990004, 990005)]
    assert mine == [b.id, a.id]
    assert [i.id for i in repo.list("dismissed", 500) if i.book_id in (990004, 990005)] == [a.id]
    assert len(repo.list(None, 1)) == 1


def test_a_failed_draft_sinks_the_row_behind_the_ones_never_failed(repo):
    old = repo.add(Improvement("parsing", "F1", {}, book_id=990006))
    new = repo.add(Improvement("parsing", "F2", {}, book_id=990007))
    mine = lambda: [i.id for i in repo.undrafted(500) if i.book_id in (990006, 990007)]  # noqa: E731
    assert mine() == [old.id, new.id]
    repo.add_draft_failure(old.id)
    assert mine() == [new.id, old.id]
    repo.add_draft_failure(new.id)
    assert mine() == [old.id, new.id]           # one failure each: age decides again
    repo.add_draft_failure(10**12)              # an unknown id is no error
    with connect() as c:
        counts = dict(c.execute("SELECT id, draft_failures FROM improvement WHERE id = ANY(%s)",
                                ([old.id, new.id],)).fetchall())
    assert counts == {old.id: 1, new.id: 1}
