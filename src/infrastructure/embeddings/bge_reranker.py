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

from domain.retrieval.ports import Reranker  # noqa: F401  (documents the contract)
from infrastructure.config.settings import settings
from shared.contracts.progress import NullProgress, ProgressReporter

from .bge_m3 import _device

# Fragments run to ~700 words at the ceiling; 1024 tokens covers that plus the
# question without paying for the model's full 8192 context on every pair.
_MAX_LENGTH = 1024
_BATCH = 8


class BgeReranker:
    """Implements domain.retrieval.ports.Reranker."""

    def __init__(self, progress: ProgressReporter | None = None):
        self._model = None
        self._tokenizer = None
        self.progress = progress or NullProgress()

    def _load_model(self):
        if self._model is None:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            settings().models_dir.mkdir(parents=True, exist_ok=True)
            self.progress.detail(
                f"loading {settings().reranker_model} on {_device()}")
            cache = str(settings().models_dir)
            name = settings().reranker_model
            self._tokenizer = AutoTokenizer.from_pretrained(name, cache_dir=cache)
            model = AutoModelForSequenceClassification.from_pretrained(
                name, cache_dir=cache)
            model.eval()
            model.to(_device())
            if _device() == "cuda":
                model.half()
            self._model = model
            self._torch = torch
        return self._model

    def score(self, question: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        model = self._load_model()
        torch = self._torch
        scores: list[float] = []
        for start in range(0, len(texts), _BATCH):
            batch = texts[start:start + _BATCH]
            self.progress.detail(
                f"reranking {start + len(batch)}/{len(texts)} passages")
            inputs = self._tokenizer(
                [question] * len(batch), batch, padding=True, truncation=True,
                max_length=_MAX_LENGTH, return_tensors="pt",
            ).to(_device())
            with torch.no_grad():
                logits = model(**inputs).logits.view(-1).float()
            # Sigmoid so --explain shows a 0..1 number instead of a raw logit.
            scores.extend(torch.sigmoid(logits).tolist())
        return scores
