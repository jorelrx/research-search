"""A slow strategy must not hold completed strategies past the deadline."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from application.retrieval import search_acervo

from application.retrieval.search_acervo import SearchAcervo
from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from domain.retrieval.result import Result


def test_a_timed_out_strategy_does_not_block_the_response():
    release = threading.Event()
    started = threading.Event()

    class Slow:
        name = "slow"

        def execute(self, *args):
            started.set()
            release.wait(3)
            return []

    class Fast:
        name = "fast"

        def execute(self, *args):
            return [Result(book_id=11, path="1.f1", score=1.0, strategy=self.name)]

    search = SearchAcervo(
        strategies=[Slow(), Fast()], prepare_query=None, hydrator=None,
        neighborhood=None, weights={}, rrf_k=60, strategy_limit=10,
        strategy_timeout=0.05, default_top=8)
    with ThreadPoolExecutor(max_workers=1) as caller:
        future = caller.submit(search._run_strategies, Query(text="test"), Filters())
        try:
            assert started.wait(1)
            lists, warnings = future.result(timeout=0.5)
            assert lists["fast"][0].path == "1.f1"
            assert lists["slow"] == []
            assert warnings == ["slow: timed out"]
        finally:
            release.set()


def test_an_empty_strategy_list_is_a_valid_empty_search():
    search = SearchAcervo(
        strategies=[], prepare_query=None, hydrator=None, neighborhood=None,
        weights={}, rrf_k=60, strategy_limit=10, strategy_timeout=0.05,
        default_top=8)
    assert search._run_strategies(Query(text="test"), Filters()) == ({}, [])


def test_repeated_timeouts_do_not_accumulate_queued_work(monkeypatch):
    release = threading.Event()
    started = threading.Event()

    class Executor(ThreadPoolExecutor):
        submitted = 0

        def submit(self, *args, **kwargs):
            self.submitted += 1
            return super().submit(*args, **kwargs)

    class Slow:
        name = "slow"

        def execute(self, *args):
            started.set()
            release.wait(3)
            return []

    executor = Executor(max_workers=1)
    monkeypatch.setattr(search_acervo, "_STRATEGY_EXECUTOR", executor)
    monkeypatch.setattr(search_acervo, "_STRATEGY_SLOTS", threading.BoundedSemaphore(1),
                        raising=False)
    search = SearchAcervo(
        strategies=[Slow()], prepare_query=None, hydrator=None, neighborhood=None,
        weights={}, rrf_k=60, strategy_limit=10, strategy_timeout=0.01, default_top=8)
    try:
        search._run_strategies(Query(text="first"), Filters())
        assert started.wait(1)
        for _ in range(20):
            search._run_strategies(Query(text="another"), Filters())
        assert executor.submitted == 1
    finally:
        release.set()
        executor.shutdown()
