"""SearchAcervo.resolve(): the active configuration decides strategies, weights,
k, the sparse floor and the rerank shortlist; growth searches carry its version."""
from __future__ import annotations

from types import SimpleNamespace

from application.growth.budget import LlmBudget
from application.growth.judge_sample import JudgeSample
from application.growth.record_search import RecordSearch
from application.growth.search_and_judge import SearchAndJudge, resolved_search
from application.retrieval.search_acervo import SearchAcervo
from domain.chunking.fragment import Fragment
from domain.retrieval.filters import Filters
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from domain.retrieval.search_config import SearchParams

from test_search_and_judge import CountingLedger, FakeJudge, FakeLog, FakePassages

P_LEX = SearchParams.of(["lexical"], {"lexical": 1.0}, 30, 0.05, 12)
P_DENSE = SearchParams.of(["dense"], {"dense": 1.0}, 60, 0.05, 12)
P_ALL = SearchParams.of(["dense", "sparse", "lexical"],
                        {"dense": 1.0, "sparse": 0.5, "lexical": 1.4}, 45, 0.2, 20)


class _Fixed:
    """A strategy that returns fixed (path, score) rows, or raises."""

    def __init__(self, name: str, rows=(), raises: Exception | None = None):
        self.name = name
        self.rows = list(rows)
        self.raises = raises

    def execute(self, query, filters, limit):
        if self.raises is not None:
            raise self.raises
        return [Result(book_id=11, path=p, score=s, strategy=self.name) for p, s in self.rows]


ROWS = {"dense": [("dense-only", 0.9)], "sparse": [("sparse-only", 0.5)],
        "lexical": [("lex-only", 0.8)]}


def _factory(names):
    return [_Fixed(n, ROWS[n]) for n in names]


class _Hydrator:
    def hydrate(self, keys):
        return {key: HydratedFragment(
            fragment=Fragment(book_id=11, path=key.split(":")[1], work_key=key,
                              global_order=0, text=f"text of {key}"),
            book_title="Alice", author_names=["Carroll"], url="http://x")
            for key in keys}


class _NoNeighbours:
    def expand(self, passages):
        return None


class FixedSource:
    def __init__(self, params: SearchParams, version: int | None):
        self.params, self.version = params, version
        self.calls = 0

    def current(self):
        self.calls += 1
        return self.params, self.version


def _search(config=None, strategies=None, factory=_factory,
            weights=None, **kw) -> SearchAcervo:
    return SearchAcervo(
        strategies=strategies if strategies is not None else _factory(["dense", "lexical"]),
        prepare_query=lambda question: Query(text=question),
        hydrator=_Hydrator(), neighborhood=_NoNeighbours(),
        weights=weights or {"dense": 1.0, "lexical": 1.0}, rrf_k=60, strategy_limit=50,
        strategy_timeout=5, default_top=8, config=config, strategy_factory=factory, **kw)


def test_without_a_config_resolve_is_the_search_itself() -> None:
    search = _search()
    assert search.resolve() is search
    assert resolved_search(search) is search and search.config_version is None


def test_resolve_applies_the_active_params() -> None:
    source = FixedSource(P_LEX, 5)
    search = _search(config=source)
    r = search.resolve()
    assert [s.name for s in r.strategies] == ["lexical"] and r.rrf_k == 30
    assert r.config_version == 5 and r.config is None
    assert source.calls == 1


def test_resolve_carries_every_tunable_knob() -> None:
    r = _search(config=FixedSource(P_ALL, 7)).resolve()
    assert [s.name for s in r.strategies] == ["dense", "sparse", "lexical"]
    assert r.weights == {"dense": 1.0, "sparse": 0.5, "lexical": 1.4}
    assert (r.rrf_k, r.sparse_floor, r.rerank_candidates) == (45, 0.2, 20)


def test_a_resolved_search_answers_with_the_config_strategies() -> None:
    passages, _, _ = _search(config=FixedSource(P_LEX, 5))("q", Filters())
    assert {p.fragment.path for p in passages} == {"lex-only"}


def test_the_sparse_floor_drops_a_weak_sparse_list() -> None:
    weak = [_Fixed("dense", [("d", 0.9)]), _Fixed("sparse", [("s", 0.01)])]
    passages, _, _ = _search(strategies=weak, sparse_floor=0.05,
                             weights={"dense": 1.0, "sparse": 1.0})("q", Filters())
    assert {p.fragment.path for p in passages} == {"d"}


def test_a_sparse_list_at_the_floor_is_kept() -> None:
    strong = [_Fixed("dense", [("d", 0.9)]), _Fixed("sparse", [("s", 0.05)])]
    passages, _, _ = _search(strategies=strong, sparse_floor=0.05,
                             weights={"dense": 1.0, "sparse": 1.0})("q", Filters())
    assert {p.fragment.path for p in passages} == {"d", "s"}


def test_without_a_floor_a_weak_sparse_list_votes() -> None:
    weak = [_Fixed("dense", [("d", 0.9)]), _Fixed("sparse", [("s", 0.01)])]
    passages, _, _ = _search(strategies=weak,
                             weights={"dense": 1.0, "sparse": 1.0})("q", Filters())
    assert {p.fragment.path for p in passages} == {"d", "s"}


def _helper(search, log):
    return SearchAndJudge(search, RecordSearch(log), log, JudgeSample(log, FakePassages()))


def test_the_broken_rule_counts_the_resolved_strategies() -> None:
    # The base has two strategies; the active config keeps only dense, which fails:
    # one warning for one configured strategy is the 503 rule.
    def factory(names):
        return [_Fixed(n, raises=RuntimeError("qdrant down")) for n in names]

    search = _search(config=FixedSource(P_DENSE, 4), factory=factory)
    log = FakeLog()
    out = _helper(search, log)("q", {}, "rerun", FakeJudge(),
                               LlmBudget(CountingLedger(), "c", 5))
    assert out.broken is True
    assert [(r.status, r.config_version) for r in log.records] == [(503, 4)]


def test_growth_searches_record_the_config_version() -> None:
    log = FakeLog()
    _helper(_search(config=FixedSource(P_LEX, 5)), log)(
        "q", {}, "rerun", FakeJudge(), LlmBudget(CountingLedger(), "c", 5))
    assert log.records[0].config_version == 5


def test_the_search_and_judge_resolves_once_per_question() -> None:
    source = FixedSource(P_LEX, 5)
    _helper(_search(config=source), FakeLog())(
        "q", {}, "rerun", FakeJudge(), LlmBudget(CountingLedger(), "c", 5))
    assert source.calls == 1


def test_the_production_sparse_adapter_can_be_built_without_its_own_floor() -> None:
    from presentation.strategies import build_strategies
    from infrastructure.config.settings import settings
    [unfloored] = build_strategies(["sparse"], sparse_floor=0.0)
    assert unfloored.min_top_score == 0.0
    [configured] = build_strategies(["sparse"])
    assert configured.min_top_score == settings().sparse_min_top_score   # as before


def _request(search):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        container=SimpleNamespace(search_acervo=search))))


def test_the_route_answers_with_the_resolved_search() -> None:
    """`GET /search` counts the 503 rule over the strategies that actually run."""
    from presentation.api.routers import search as router
    resolved = router._search_for(_request(_search(config=FixedSource(P_LEX, 5))), None)
    assert [s.name for s in resolved.strategies] == ["lexical"]
    assert resolved.config is None and resolved.config_version == 5


def test_the_strategy_override_still_wins_over_the_active_config(monkeypatch) -> None:
    from presentation.api.routers import search as router
    built = []

    def factory(names):
        built.append(list(names))
        return _factory(names)

    def never(*args, **kwargs):
        raise AssertionError("the search's own factory builds the override")

    monkeypatch.setattr(router, "build_strategies", never)
    base = _search(config=FixedSource(P_LEX, 5), factory=factory)
    search = router._search_for(_request(base), ["dense"])
    passages, _, _ = search("q", Filters())
    assert {p.fragment.path for p in passages} == {"dense-only"}
    # The active config's k still holds under the override, and the adapters
    # come from the same factory the configuration's do.
    assert (search.rrf_k, search.config_version) == (30, 5)
    assert built == [["lexical"], ["dense"]]


def test_without_a_factory_the_override_builds_the_configured_adapters(monkeypatch) -> None:
    from presentation.api.routers import search as router
    built = []

    def fake_build(names, sparse_floor=None):
        built.append((list(names), sparse_floor))
        return _factory(names)

    monkeypatch.setattr(router, "build_strategies", fake_build)
    search = router._search_for(_request(_search(factory=None)), ["dense"])
    assert [s.name for s in search.strategies] == ["dense"]
    assert built == [(["dense"], None)]
