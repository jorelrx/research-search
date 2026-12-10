"""`BgeReranker` without downloading anything: a fake tokenizer and model on
the installed CPU torch. What matters is that sorting the batches by length
never reorders the scores, and that every knob reaches the tokenizer."""
from __future__ import annotations

import math

import pytest
import torch

from infrastructure.config.settings import Settings, settings
from infrastructure.embeddings.bge_reranker import BgeReranker, rerank_fingerprint

_KNOBS = ("RERANK_MAX_LENGTH", "RERANK_BATCH", "RERANK_PRECISION", "RERANK_THREADS",
          "RERANK_CANDIDATES", "RERANKER_MODEL")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in _KNOBS:
        monkeypatch.delenv(name, raising=False)
    settings.cache_clear()
    yield
    settings.cache_clear()


class _Inputs(dict):
    def to(self, device):
        return self


class FakeTokenizer:
    """Records each batch (by text length) and the max_length it was given."""

    def __init__(self) -> None:
        self.batches: list[list[int]] = []
        self.max_lengths: list[int] = []

    def __call__(self, questions, texts, padding, truncation, max_length, return_tensors):
        self.batches.append([len(t) for t in texts])
        self.max_lengths.append(max_length)
        return _Inputs(lengths=torch.tensor([len(t) for t in texts], dtype=torch.float32))


class FakeModel:
    def __call__(self, lengths):
        return type("Out", (), {"logits": (lengths / 10).view(-1, 1)})()


def _reranker(**overrides) -> BgeReranker:
    reranker = BgeReranker(**overrides)
    reranker._tokenizer = FakeTokenizer()
    reranker._model = FakeModel()
    reranker._torch = torch
    return reranker


TEXTS = ["a" * 30, "b" * 5, "c" * 50, "d" * 1, "e" * 20]


def test_scores_come_back_in_input_order() -> None:
    reranker = _reranker(batch=2, sort_by_length=True)
    scores = reranker.score("q", TEXTS)
    expected = [1 / (1 + math.exp(-len(t) / 10)) for t in TEXTS]
    assert scores == pytest.approx(expected)
    assert sorted(range(5), key=scores.__getitem__) == sorted(
        range(5), key=lambda i: len(TEXTS[i]))


def test_batches_are_sorted_by_length() -> None:
    reranker = _reranker(batch=2, sort_by_length=True)
    reranker.score("q", TEXTS)
    assert reranker._tokenizer.batches == [[50, 30], [20, 5], [1]]
    unsorted = _reranker(batch=2, sort_by_length=False)
    assert unsorted.score("q", TEXTS) == pytest.approx(reranker.score("q", TEXTS))
    assert unsorted._tokenizer.batches == [[30, 5], [50, 1], [20]]


def test_overrides_and_settings_reach_the_tokenizer(monkeypatch) -> None:
    reranker = _reranker(max_length=512)
    reranker.score("q", ["x"])
    assert reranker._tokenizer.max_lengths == [512]

    monkeypatch.setenv("RERANK_MAX_LENGTH", "384")
    monkeypatch.setenv("RERANK_BATCH", "3")
    settings.cache_clear()
    assert Settings().rerank_max_length == 384
    from_settings = _reranker()
    from_settings.score("q", TEXTS)
    assert set(from_settings._tokenizer.max_lengths) == {384}
    assert [len(b) for b in from_settings._tokenizer.batches] == [3, 2]


def test_defaults_are_todays_configuration() -> None:
    s = Settings()
    assert s.rerank_precision in ("fp32", "bf16", "int8")
    assert s.rerank_threads >= 0


def test_unknown_precision_is_refused(monkeypatch) -> None:
    monkeypatch.setenv("RERANK_PRECISION", "fp8")
    with pytest.raises(ValueError):
        Settings()


def test_fingerprint_changes_with_each_setting(monkeypatch) -> None:
    base = BgeReranker().fingerprint
    assert BgeReranker().fingerprint == base
    assert BgeReranker(max_length=17).fingerprint != base
    assert BgeReranker(precision="int8" if Settings().rerank_precision != "int8"
                       else "fp32").fingerprint != base
    assert BgeReranker(batch=Settings().rerank_batch + 1).fingerprint != base
    assert BgeReranker(sort_by_length=False).fingerprint != base
    monkeypatch.setenv("RERANKER_MODEL", "some/other-reranker")
    settings.cache_clear()
    assert BgeReranker().fingerprint != base


def test_settings_fingerprint_includes_the_candidates(monkeypatch) -> None:
    base = rerank_fingerprint(Settings())
    assert rerank_fingerprint(Settings()) == base
    monkeypatch.setenv("RERANK_CANDIDATES", "7")
    assert rerank_fingerprint(Settings()) != base


class _SlowModel(FakeModel):
    """Records whether two forward passes ever overlapped."""

    def __init__(self) -> None:
        import threading

        self.active = 0
        self.max_concurrent = 0
        self._guard = threading.Lock()

    def __call__(self, lengths):
        import time

        with self._guard:
            self.active += 1
            self.max_concurrent = max(self.max_concurrent, self.active)
        time.sleep(0.02)
        with self._guard:
            self.active -= 1
        return super().__call__(lengths)


def test_concurrent_scores_are_serialised() -> None:
    """The search requests and the `gap_analysis` worker share one instance."""
    import threading

    reranker = _reranker(batch=2)
    reranker._model = slow = _SlowModel()
    threads = [threading.Thread(target=reranker.score, args=("q", TEXTS)) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert slow.max_concurrent == 1


def test_the_model_loads_once_under_concurrent_first_calls(monkeypatch) -> None:
    import threading
    import time

    reranker = BgeReranker()
    loads = []

    def load():
        if reranker._model is None:
            loads.append(1)
            time.sleep(0.05)
            reranker._tokenizer = FakeTokenizer()
            reranker._torch = torch
            reranker._model = FakeModel()
        return reranker._model

    monkeypatch.setattr(reranker, "_load_unlocked", load)
    threads = [threading.Thread(target=reranker.score, args=("q", TEXTS)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert loads == [1]
