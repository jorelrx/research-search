"""SearchConfigRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

from dataclasses import replace

import pytest

from domain.retrieval.search_config import ACTIVE_CHANGED, SearchParams
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.search_config_repository import (
    SearchConfigRepository,
)

pytestmark = pytest.mark.live

P1 = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.2}, 60, 0.05, 12)
P2 = replace(P1, rrf_k=30)


@pytest.fixture
def repo(isolated_instance):
    with connect() as c:
        saved = c.execute(
            "SELECT version, params, created_at, origin, active, measures, activated_at "
            "FROM search_config ORDER BY version").fetchall()
        c.execute("DELETE FROM search_config")
    yield SearchConfigRepository()
    with connect() as c:
        c.execute("DELETE FROM search_config")
        for row in saved:
            c.execute(
                "INSERT INTO search_config (version, params, created_at, origin, active, "
                "measures, activated_at) VALUES (%s, %s::jsonb, %s, %s, %s, %s::jsonb, %s)",
                (row[0], __import__("json").dumps(row[1]), row[2], row[3], row[4],
                 __import__("json").dumps(row[5]), row[6]))


def test_the_first_config_is_version_one_from_env(repo):
    cfg = repo.ensure_initial(P1)
    assert (cfg.version, cfg.origin, cfg.active, cfg.params) == (1, "env", True, P1)
    assert repo.ensure_initial(P2).params == P1          # a second call writes nothing


def test_adding_an_active_config_deactivates_the_previous(repo):
    repo.ensure_initial(P1)
    two = repo.add(P2, "growth", True, {"net_wins": 4})
    assert two.version == 2 and repo.active().version == 2 and not repo.get(1).active
    assert repo.get(2).measures == {"net_wins": 4}
    assert repo.get(2).activated_at is not None


def test_an_accepted_tune_activates_only_while_the_version_it_beat_is_active(repo):
    repo.ensure_initial(P1)
    two = repo.add(P2, "growth", True, {"accepted": True, "reasons": []}, expected_active=1)
    assert two.active and repo.active().version == 2
    # Version 1 is no longer the active one: the tune that beat it stays inactive.
    three = repo.add(replace(P1, rrf_k=90), "growth", True,
                     {"accepted": True, "reasons": []}, expected_active=1)
    assert not three.active and repo.active().version == 2
    assert three.measures == {"accepted": False, "reasons": [ACTIVE_CHANGED]}
    assert repo.get(3).measures == three.measures and repo.get(3).activated_at is None


def test_a_rejected_config_is_recorded_inactive(repo):
    repo.ensure_initial(P1)
    assert not repo.add(P2, "growth", False, {"accepted": False}).active
    assert repo.active().version == 1


def test_activate_goes_back_to_any_version_and_refuses_an_unknown_one(repo):
    repo.ensure_initial(P1)
    repo.add(P2, "user", True, {})
    assert repo.activate(1).active and repo.active().version == 1
    assert repo.activate(99) is None and repo.active().version == 1


def test_the_list_is_newest_first(repo):
    repo.ensure_initial(P1)
    repo.add(P2, "growth", False, {})
    assert [c.version for c in repo.list(10)] == [2, 1]
    assert len(repo.list(1)) == 1


def test_an_empty_table_has_no_active_config(repo):
    assert repo.active() is None and repo.get(1) is None
