"""The search configuration routes over a fake container."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from domain.retrieval.search_config import SearchConfig, SearchParams
from presentation.api.main import app

_AT = datetime(2026, 11, 28, tzinfo=timezone.utc)


def _params(**over) -> SearchParams:
    base = dict(strategies=("dense", "lexical"), weights={"dense": 1.0, "lexical": 1.0},
                rrf_k=60, sparse_min_top_score=0.05, rerank_candidates=12)
    base.update(over)
    return SearchParams.of(**base)


class FakeStore:
    def __init__(self):
        self.configs = {
            1: SearchConfig(1, _params(), "env", False, _AT, {}, _AT),
            2: SearchConfig(2, _params(rrf_k=30), "growth", True, _AT, {"top1": 0.8}, _AT),
        }
        self.added = []

    def active(self):
        return next((c for c in self.configs.values() if c.active), None)

    def list(self, limit):
        return sorted(self.configs.values(), key=lambda c: -c.version)[:limit]

    def add(self, params, origin, active, measures):
        version = max(self.configs, default=0) + 1
        self.added.append((params, origin, active, measures))
        self.configs[version] = SearchConfig(version, params, origin, active, _AT, measures,
                                             _AT if active else None)
        return self.configs[version]

    def activate(self, version):
        if version not in self.configs:
            return None
        for v, c in list(self.configs.items()):
            self.configs[v] = SearchConfig(v, c.params, c.origin, v == version, c.created_at,
                                           c.measures, c.activated_at)
        return self.configs[version]


class FakeActive:
    def __init__(self):
        self.invalidated = 0

    def invalidate(self):
        self.invalidated += 1


@pytest.fixture
def env():
    store, active = FakeStore(), FakeActive()
    app.state.container = SimpleNamespace(search_configs=store, active_search_config=active)
    yield TestClient(app), store, active
    del app.state.container


def test_the_config_list_carries_the_active_one(env) -> None:
    client, _, _ = env
    body = client.get("/search/config").json()
    assert body["active"]["version"] == 2 and [c["version"] for c in body["configs"]] == [2, 1]
    assert body["active"]["params"]["weights"] == {"dense": 1.0, "lexical": 1.0}
    assert body["active"]["measures"] == {"top1": 0.8}


def test_the_config_list_respects_its_limit(env) -> None:
    client, _, _ = env
    assert len(client.get("/search/config", params={"limit": 1}).json()["configs"]) == 1
    assert client.get("/search/config", params={"limit": 0}).status_code == 422


def test_activate_switches_and_invalidates_the_cache(env) -> None:
    client, _, active = env
    assert client.post("/search/config/1/activate").json()["active"] is True
    assert active.invalidated == 1


def test_activate_an_unknown_version_is_404(env) -> None:
    client, _, active = env
    r = client.post("/search/config/99/activate")
    assert r.status_code == 404 and r.json() == {"detail": "search config 99 not found"}
    assert active.invalidated == 0


def test_a_user_config_inherits_what_it_leaves_out(env) -> None:
    client, store, active = env
    r = client.post("/search/config", json={"strategies": ["dense", "sparse", "lexical"]})
    assert r.status_code == 201 and r.json()["origin"] == "user" and r.json()["active"] is False
    assert r.json()["params"]["rrf_k"] == 30 and active.invalidated == 0
    assert r.json()["params"]["rerank_candidates"] == 12
    assert store.added[0][2] is False


def test_weights_merge_over_the_active_ones(env) -> None:
    client, _, _ = env
    r = client.post("/search/config", json={"weights": {"lexical": 1.4}})
    assert r.json()["params"]["weights"] == {"dense": 1.0, "lexical": 1.4}


def test_creating_with_activate_invalidates(env) -> None:
    client, store, active = env
    r = client.post("/search/config", json={"rrf_k": 40, "activate": True})
    assert r.status_code == 201 and r.json()["active"] is True
    assert store.added[0][2] is True and active.invalidated == 1


def test_an_invalid_user_config_is_422_with_every_error(env) -> None:
    client, store, active = env
    r = client.post("/search/config", json={"strategies": [], "rrf_k": 0})
    assert r.status_code == 422 and len(r.json()["detail"]) == 2 and store.added == []
    assert active.invalidated == 0


def test_a_weight_for_an_unknown_strategy_is_422_and_nothing_is_written(env) -> None:
    client, store, active = env
    r = client.post("/search/config", json={"weights": {"lexcial": 1.4}})
    assert r.status_code == 422 and store.added == [] and active.invalidated == 0
    assert r.json()["detail"] == [
        "weight for unknown strategy 'lexcial' — known: dense, sparse, lexical"]


def test_an_out_of_range_version_is_422_not_a_server_error(env) -> None:
    client, _, active = env
    assert client.post(f"/search/config/{2**31}/activate").status_code == 422
    assert active.invalidated == 0


def test_with_no_active_config_a_new_one_inherits_the_cached_settings(env) -> None:
    client, store, active = env
    store.configs = {}
    active.current = lambda: (_params(rrf_k=77), None)
    r = client.post("/search/config", json={"rerank_candidates": 5})
    assert r.status_code == 201 and r.json()["params"]["rrf_k"] == 77
    assert r.json()["params"]["rerank_candidates"] == 5


class FakeJobs:
    def __init__(self):
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "t1"


@pytest.fixture
def client():
    saved = dict(app.state._state)
    jobs = FakeJobs()
    app.state.container = SimpleNamespace(search_configs=FakeStore(),
                                          active_search_config=FakeActive())
    app.state.jobs = jobs
    yield TestClient(app), jobs
    app.state._state.clear()
    app.state._state.update(saved)


def test_tune_enqueues_a_tune_search_job(client) -> None:
    http, jobs = client
    r = http.post("/search/config/tune")
    assert r.status_code == 202
    assert r.json() == {"job_id": "t1", "state": "queued", "events": "/jobs/t1/events"}
    assert jobs.enqueued == [("tune_search", None, {"manual": True})]
