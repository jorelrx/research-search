"""`tools/evaluate.py --mind`: the paths through the mind in the ablation."""
from __future__ import annotations

import json
import sys

import by_book
import evaluate
import gold
from application.evaluation.metrics import degradation_pairs
from domain.retrieval.result import Result
from test_evaluation_facades import FIXED, QUERIES, _captured, _Hydrator


def test_mind_configs_are_each_path_alone_and_added_to_production():
    configs = evaluate.mind_configs("dense,lexical")
    assert configs == [
        {"name": "concept", "strategies": ["concept"]},
        {"name": "claim", "strategies": ["claim"]},
        {"name": "dense+lexical+concept", "strategies": ["dense", "lexical", "concept"]},
        {"name": "dense+lexical+claim", "strategies": ["dense", "lexical", "claim"]},
    ]
    pairs = degradation_pairs(list(evaluate.CONFIGS) + configs)
    assert ("dense+lexical", "dense+lexical+concept") in pairs
    assert ("concept", "dense+lexical+concept") in pairs


def test_a_mind_run_reuses_only_entries_with_the_mind_rankings_of_that_mind():
    corpus = {"11": {"count": 1}}
    mind = {"claims": 3}
    with_mind = {"dense": [], "concept": [], "claim": []}
    cache = {"corpus": corpus, "mind": mind, "questions": {
        "q0": {"question": "question 0", "rankings": with_mind},
        "q1": {"question": "question 1", "rankings": {"dense": []}}}}
    queries = QUERIES[:2]
    assert set(evaluate.reusable(cache, corpus, queries, mind)) == {"q0"}
    assert evaluate.reusable(cache, corpus, queries, {"claims": 4}) == {}
    # Without --mind nothing about the mind is asked.
    assert set(evaluate.reusable(cache, corpus, queries)) == {"q0", "q1"}


def _fake_stores(monkeypatch, claim_fails: bool):
    from infrastructure.embeddings import bge_m3
    from infrastructure.persistence.postgres.repositories import lexical_strategy
    from infrastructure.persistence.qdrant.repositories import dense_strategy, sparse_strategy

    class _Model:
        def encode_query(self, text):
            return [1.0], {}

    def _strategy(name, fails=False):
        class _Strategy:
            def __init__(self, **kwargs):
                self.name = name

            def execute(self, query, filters, limit):
                if fails:
                    raise RuntimeError("Collection `claims` doesn't exist!\nmore")
                return [Result(book_id=11, path=f"{name}0", score=0.5, strategy=name)]
        return _Strategy

    monkeypatch.setattr(bge_m3, "BgeM3", _Model)
    monkeypatch.setattr(dense_strategy, "DenseStrategy", _strategy("dense"))
    monkeypatch.setattr(sparse_strategy, "SparseStrategy", _strategy("sparse"))
    monkeypatch.setattr(lexical_strategy, "LexicalStrategy", _strategy("lexical"))
    monkeypatch.setattr(evaluate, "mind_strategies", lambda model: [
        _strategy("concept")(), _strategy("claim", fails=claim_fails)()])


def test_capture_with_mind_keeps_the_mind_rankings(monkeypatch, capsys):
    _fake_stores(monkeypatch, claim_fails=False)
    captured = evaluate.capture(QUERIES[:2], mind=True)
    assert set(captured["q0"]) == {"dense", "sparse", "lexical", "concept", "claim"}
    assert captured["q1"]["claim"] == [[11, "claim0", 0.5]]
    assert set(evaluate.capture(QUERIES[:1])["q0"]) == {"dense", "sparse", "lexical"}


def test_a_failing_mind_strategy_warns_and_is_not_cached(monkeypatch, capsys):
    _fake_stores(monkeypatch, claim_fails=True)
    captured = evaluate.capture(QUERIES[:2], mind=True)
    assert all("claim" not in rankings for rankings in captured.values())
    assert all("concept" in rankings for rankings in captured.values())
    out = capsys.readouterr().out
    assert out.count("claim: failed (Collection `claims` doesn't exist!)") == 1


def test_main_with_mind_measures_and_stores_the_mind_fingerprint(tmp_path, monkeypatch,
                                                                capsys):
    corpus = {"11": {"count": 20, "content": "c1", "ingestion": "t", "context": "x"}}
    mind = {"claims": 7}
    calls: list = []

    def fake_capture(pending, mind=False):
        calls.append(([e["id"] for e in pending], mind))
        full = _captured()
        return {e["id"]: {**full[e["id"]],
                          **({"concept": [[11, "p3", 2.0]], "claim": [[11, "p4", 0.9]]}
                             if mind else {})}
                for e in pending}

    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "PassageHydrationRepository", _Hydrator)
    monkeypatch.setattr(evaluate, "corpus_fingerprint", lambda: corpus)
    monkeypatch.setattr(evaluate, "mind_fingerprint", lambda: mind)
    monkeypatch.setattr(evaluate, "capture", fake_capture)
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    monkeypatch.setattr(evaluate, "CACHE", tmp_path / ".cache_evaluation")
    monkeypatch.setattr(gold, "load_required", lambda: list(QUERIES))
    monkeypatch.setattr(gold, "load_by_book", lambda: {})
    monkeypatch.setattr(by_book, "ingested_books", lambda: {11: "Eleven"})

    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["evaluate.py", *argv])
        assert evaluate.main() == 0
        return capsys.readouterr().out

    out = run()                                   # a plain run: no mind
    assert "dense+lexical+concept" not in out
    out = run("--mind")                           # the cache lacks the mind rankings
    assert "dense+lexical+concept" in out and "dense+lexical+claim" in out
    cache = json.loads((tmp_path / ".cache_evaluation" / "rankings.json").read_text())
    assert cache["mind"] == mind
    run()                                         # a plain run keeps the mind's cache
    cache = json.loads((tmp_path / ".cache_evaluation" / "rankings.json").read_text())
    assert cache["mind"] == mind and "concept" in cache["questions"]["q0"]["rankings"]
    run("--mind")                                 # reused: same mind
    mind = {"claims": 8}
    run("--mind")                                 # the mind changed: captured again
    assert [m for _, m in calls] == [False, True, True]
    assert all(len(ids) == len(QUERIES) for ids, _ in calls)
