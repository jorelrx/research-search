"""BGE reranker: a cross-encoder that reads question and passage together.

Where BGE-M3 encodes the two sides separately and compares vectors, this model
runs one forward pass per (question, passage) pair, so every word of the
question can attend to every word of the passage. That is why it is more
accurate and why it cannot be indexed — it only ever runs over the shortlist
`SearchAcervo` hands it.

Driven through `transformers` directly rather than through FlagEmbedding's
`FlagReranker`: that class calls `tokenizer.prepare_for_model`, which
transformers 5.x removed, so it raises on this environment. The sequence
classification head below is what the model card documents anyway.

Loading costs as much as the embedder and the pairs are not free, which is why
the CLI keeps it behind `--rerank`.
"""
from __future__ import annotations

import hashlib
import json
import threading

from domain.retrieval.ports import Reranker  # noqa: F401  (documents the contract)
from infrastructure.config.settings import Settings, settings
from shared.contracts.progress import NullProgress, ProgressReporter

from .bge_m3 import _device


def _sha1(values: list) -> str:
    return hashlib.sha1(json.dumps(values).encode("utf-8")).hexdigest()


def rerank_fingerprint(s: Settings) -> str:
    """What decides a cross-encoder score under these settings: the model,
    tokens per pair, precision, batch, length-sorted batches, and how many
    candidates the shortlist has. A cache keyed by it never reuses a score
    computed under another configuration."""
    return _sha1([s.reranker_model, s.rerank_max_length, s.rerank_precision,
                  s.rerank_batch, True, s.rerank_candidates])


class BgeReranker:
    """Implements domain.retrieval.ports.Reranker.

    Every knob defaults to `settings()` (`RERANK_MAX_LENGTH`, `RERANK_BATCH`,
    `RERANK_PRECISION`, `RERANK_THREADS`); the keyword overrides exist for
    `tools/measure_rerank.py`. With `sort_by_length` the pairs run in batches
    of similar length (longest first), so padding is paid once per batch
    rather than up to the longest text of the shortlist; the scores always
    come back in the order of `texts`.
    """

    def __init__(self, progress: ProgressReporter | None = None, *,
                 max_length: int | None = None, batch: int | None = None,
                 precision: str | None = None, threads: int | None = None,
                 sort_by_length: bool = True):
        s = settings()
        self.model_name = s.reranker_model
        self.max_length = s.rerank_max_length if max_length is None else max_length
        self.batch = s.rerank_batch if batch is None else batch
        self.precision = s.rerank_precision if precision is None else precision
        self.threads = s.rerank_threads if threads is None else threads
        self.sort_by_length = sort_by_length
        if self.precision not in ("fp32", "bf16", "int8"):
            raise ValueError(f"unknown reranker precision {self.precision!r}")
        self._model = None
        self._tokenizer = None
        self.progress = progress or NullProgress()
        # One instance serves the search requests (`rerank=true`) and the
        # `gap_analysis` worker: loading and scoring are serialised here, as
        # in `BgeM3`, so the model is loaded once and never run by two
        # threads at a time. Reentrant: `score` loads under the same lock.
        self._lock = threading.RLock()

    @property
    def loaded(self) -> bool:
        """The model is in memory (it loads on the first `score`)."""
        return self._model is not None

    @property
    def fingerprint(self) -> str:
        return _sha1([self.model_name, self.max_length, self.precision, self.batch,
                      self.sort_by_length])

    def _load_model(self):
        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self):
        if self._model is None:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            if self.threads > 0:
                torch.set_num_threads(self.threads)
            settings().models_dir.mkdir(parents=True, exist_ok=True)
            self.progress.detail(
                f"loading {self.model_name} on {_device()} ({self.precision})")
            cache = str(settings().models_dir)
            self._tokenizer = AutoTokenizer.from_pretrained(self.model_name,
                                                            cache_dir=cache)
            model = AutoModelForSequenceClassification.from_pretrained(
                self.model_name, cache_dir=cache)
            model.eval()
            model.to(_device())
            if _device() == "cuda":
                model.half()
            elif self.precision == "bf16":
                model.to(torch.bfloat16)
            elif self.precision == "int8":
                model = torch.ao.quantization.quantize_dynamic(
                    model, {torch.nn.Linear}, dtype=torch.qint8)
            self._model = model
            self._torch = torch
        return self._model

    def score(self, question: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        with self._lock:
            return self._score(question, texts)

    def _score(self, question: str, texts: list[str]) -> list[float]:
        model = self._load_unlocked()
        torch = self._torch
        order = list(range(len(texts)))
        if self.sort_by_length:
            order.sort(key=lambda i: -len(texts[i]))
        scores: list[float] = [0.0] * len(texts)
        for start in range(0, len(order), self.batch):
            indexes = order[start:start + self.batch]
            batch = [texts[i] for i in indexes]
            self.progress.detail(
                f"reranking {start + len(batch)}/{len(texts)} passages")
            inputs = self._tokenizer(
                [question] * len(batch), batch, padding=True, truncation=True,
                max_length=self.max_length, return_tensors="pt",
            ).to(_device())
            with torch.no_grad():
                logits = model(**inputs).logits.view(-1).float()
            # Sigmoid so --explain shows a 0..1 number instead of a raw logit.
            for i, value in zip(indexes, torch.sigmoid(logits).tolist()):
                scores[i] = value
        return scores
