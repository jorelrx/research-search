"""The search endpoint, over a fake container.

Two behaviours matter beyond plumbing: `strategy` must actually change which
adapters run, and a total strategy failure must not look like an empty acervo.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.chunking.fragment import Fragment
from domain.retrieval.passage import Passage
from presentation.api.main import app


class FakeSearch:
    """Stands in for SearchAcervo. Records how it was called."""

    def __init__(self, passages=None, warnings=None, strategy_names=("dense", "lexical")):
        self._passages = passages if passages is not None else []
        self._warnings = list(warnings or [])
        self.strategies = [type("S", (), {"name": name})() for name in strategy_names]
        self.reranker = None
        self.calls: list[tuple] = []

    def __call__(self, question, filters, top=None):
        self.calls.append((question, filters, top))
        return list(self._passages), 218, list(self._warnings)


def _passage() -> Passage:
    fragment = Fragment(
        book_id=2680, path="2.1.p3", division_path="2.1", work_key="meditations|marcus",
        global_order=41, breadcrumb="Book II > 1", text="Begin the morning by saying...",
        type="prose", role="content", voice="author", language="en", word_count=8,
    )
    return Passage(fragment=fragment, score=0.031, strategies=["dense"],
                   scores_by_strategy={"dense": 0.71}, book_title="Meditations",
                   author_names=["Marcus Aurelius"], url="https://x#a")


@pytest.fixture
def client(monkeypatch):
    """No lifespan, so nothing loads. The router reads app.state directly."""
    app.state.reranker = None
    return TestClient(app)


def _install(monkeypatch, search: FakeSearch) -> None:
    from presentation.api.routers import search as router
    monkeypatch.setattr(router, "_search_for", lambda request, names: search)


def test_a_question_returns_its_passages(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    body = client.get("/search", params={"q": "o que é ética?"}).json()
    assert body["question"] == "o que é ética?"
    assert body["candidates"] == 218
    assert body["passages"][0]["path"] == "2.1.p3"
    assert body["passages"][0]["book_title"] == "Meditations"


def test_a_passage_says_who_speaks_its_role_and_language(client, monkeypatch) -> None:
    passage = _passage()
    passage.fragment = Fragment(
        book_id=2680, path="2.1.p3", division_path="2.1", work_key="meditations|marcus",
        global_order=41, breadcrumb="Book II > 1", text="Vorwort...",
        type="prose", role="preface", voice="editor", language="de", word_count=1,
    )
    _install(monkeypatch, FakeSearch(passages=[passage]))
    first = client.get("/search", params={"q": "x"}).json()["passages"][0]
    assert first["voice"] == "editor"
    assert first["role"] == "preface"
    assert first["language"] == "de"


def test_source_notes_are_exposed_only_when_requested(client, monkeypatch):
    passage = _passage()
    passage.notes = [{"label": "1", "text": "A source footnote"}]
    _install(monkeypatch, FakeSearch(passages=[passage]))
    assert client.get("/search", params={"q": "x"}).json()["passages"][0]["notes"] is None
    response = client.get("/search", params={"q": "x", "notes": True})
    assert response.json()["passages"][0]["notes"] == passage.notes


def test_strategies_are_absent_unless_explain_is_asked_for(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    plain = client.get("/search", params={"q": "x"}).json()
    assert plain["passages"][0]["strategies"] is None

    explained = client.get("/search", params={"q": "x", "explain": True}).json()
    assert explained["passages"][0]["strategies"] == {"dense": 0.71}


def test_filters_reach_the_use_case(client, monkeypatch) -> None:
    search = FakeSearch(passages=[_passage()])
    _install(monkeypatch, search)
    client.get("/search", params={"q": "x", "book": [11, 2680],
                                  "author": "Plato", "role": "content"})
    _, filters, _ = search.calls[0]
    assert filters.books == [11, 2680]
    assert filters.authors == ["Plato"]
    assert filters.role == "content"


def test_an_unknown_strategy_is_a_422(client) -> None:
    response = client.get("/search", params={"q": "x", "strategy": "telepathy"})
    assert response.status_code == 422
    assert "telepathy" in response.text


def test_a_missing_question_is_a_422(client) -> None:
    assert client.get("/search").status_code == 422


def test_nothing_found_is_200_with_an_empty_list(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[]))
    response = client.get("/search", params={"q": "unicorns"})
    assert response.status_code == 200
    assert response.json()["passages"] == []


def test_every_strategy_failing_is_503_not_an_empty_result(client, monkeypatch) -> None:
    """The distinction the CLI never made: 'nothing matched' and 'the stores
    are down' must not read the same to an agent."""
    _install(monkeypatch, FakeSearch(
        passages=[], warnings=["dense: timed out", "lexical: connection refused"],
        strategy_names=("dense", "lexical")))
    response = client.get("/search", params={"q": "ética"})
    assert response.status_code == 503
    assert "connection refused" in response.text


def test_one_strategy_failing_is_still_200_with_the_warning(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(
        passages=[_passage()], warnings=["sparse: timed out"],
        strategy_names=("dense", "sparse", "lexical")))
    response = client.get("/search", params={"q": "ética"})
    assert response.status_code == 200
    assert response.json()["warnings"] == ["sparse: timed out"]


def test_excerpt_zero_returns_the_whole_text(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    body = client.get("/search", params={"q": "x", "excerpt": 0}).json()
    assert body["passages"][0]["text"].startswith("Begin the morning")


# -- claims=true: the claims of each passage (spec 6.4) ----------------------

CLAIM = {"id": 31, "speaker": "author", "speaker_name": "", "stance": "asserts",
         "quote": "we are free when our acts", "text_pt": "Somos livres quando",
         "concepts": [{"id": 7, "label_en": "Duration", "label_pt": "duração"}]}


class FakeConcepts:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[list] = []
        self.error = error

    def claims_for(self, keys):
        self.calls.append(list(keys))
        if self.error:
            raise self.error
        return {(2680, "2.1.p3"): [CLAIM]}


def _second_passage() -> Passage:
    passage = _passage()
    passage.fragment = Fragment(
        book_id=2680, path="2.1.p4", division_path="2.1", work_key="meditations|marcus",
        global_order=42, breadcrumb="Book II > 1", text="Not annotated.",
        type="prose", role="content", voice="author", language="en", word_count=2)
    return passage


@pytest.fixture
def concepts(monkeypatch):
    from types import SimpleNamespace
    fake = FakeConcepts()
    monkeypatch.setattr(app.state, "container",
                        SimpleNamespace(concepts=fake, log_unanswered=lambda q: None),
                        raising=False)
    return fake


def test_claims_are_absent_unless_asked(client, monkeypatch, concepts) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage(), _second_passage()]))
    body = client.get("/search", params={"q": "x"}).json()
    assert all("claims" in p and p["claims"] is None for p in body["passages"])
    assert concepts.calls == []


def test_claims_true_fetches_all_passages_in_one_call(client, monkeypatch, concepts) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage(), _second_passage()]))
    body = client.get("/search", params={"q": "x", "claims": "true"}).json()
    assert concepts.calls == [[(2680, "2.1.p3"), (2680, "2.1.p4")]]
    first, second = body["passages"]
    assert first["claims"][0]["concepts"] == [
        {"id": 7, "label_en": "Duration", "label_pt": "duração"}]
    assert first["claims"][0]["speaker"] == "author"
    assert first["claims"][0]["quote"] == CLAIM["quote"]
    assert second["claims"] == []
    assert body["warnings"] == []


def test_claims_failure_degrades_to_a_warning(client, monkeypatch, concepts) -> None:
    import psycopg
    concepts.error = psycopg.OperationalError("connection refused\ndetail")
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    response = client.get("/search", params={"q": "x", "claims": "true"})
    assert response.status_code == 200
    body = response.json()
    assert body["passages"][0]["claims"] is None
    assert body["warnings"] == ["claims: connection refused"]


def test_claims_do_not_touch_neo4j(client, monkeypatch, concepts) -> None:
    from infrastructure.persistence.neo4j import driver as neo4j_driver
    from neo4j.exceptions import ServiceUnavailable

    def down():
        raise ServiceUnavailable("neo4j is down")

    monkeypatch.setattr(neo4j_driver, "driver", down)
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    response = client.get("/search", params={"q": "x", "claims": "true"})
    assert response.status_code == 200
    assert response.json()["passages"][0]["claims"] == [CLAIM]


def test_the_strategy_override_keeps_the_active_weights(client) -> None:
    """`?strategy=` swaps the list only: weights, k and version stay the active's."""
    from dataclasses import dataclass, field

    ran = []

    @dataclass
    class Resolved:
        strategies: list = field(default_factory=list)
        weights: dict = field(default_factory=lambda: {"lexical": 1.4})
        config_version: int = 3
        strategy_factory: object = None

        def __call__(self, question, filters, top=None):
            ran.append(self)
            return [], 0, []

    class Resolvable:
        def resolve(self):
            return Resolved()

    from types import SimpleNamespace
    app.state.container = SimpleNamespace(
        search_acervo=Resolvable(), record_search=lambda *a, **k: None,
        log_unanswered=lambda q: None)
    try:
        response = client.get("/search", params={"q": "x", "strategy": "lexical"})
    finally:
        del app.state.container
    assert response.status_code == 200
    assert ran[0].weights == {"lexical": 1.4} and ran[0].config_version == 3
    assert [type(s).__name__ for s in ran[0].strategies] == ["LexicalStrategy"]
