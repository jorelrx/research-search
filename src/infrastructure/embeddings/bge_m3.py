"""BGE-M3: dense and sparse in the same forward pass.

The model is loaded once per process (takes 15-25 s on CPU). That's why
`search --interactive` exists: pay the loading cost just once.
"""
from __future__ import annotations

import threading
import uuid
from typing import Any

from infrastructure.config.settings import settings
from shared.contracts.progress import NullProgress, ProgressReporter

_model = None
NAMESPACE = uuid.NAMESPACE_URL


def _silence_flagembedding_bars() -> None:
    """Stop FlagEmbedding from drawing its own tqdm bars.

    `pre tokenize` and `Inference Embeddings` are hardcoded as
    `disable=len(sentences) < batch_size` inside FlagEmbedding, so there is no
    flag to pass and `TQDM_DISABLE` loses to an explicit `disable=`. Every
    fragment with 8+ windows drew two bars straight over our own panel. The
    surgical fix is to replace the two names its m3 module imported.
    """
    try:
        from FlagEmbedding.inference.embedder.encoder_only import m3
    except ImportError:                                            # noqa: BLE001
        return

    def quiet(original):
        def wrapper(*args, **kwargs):
            kwargs["disable"] = True
            return original(*args, **kwargs)
        return wrapper

    if not getattr(m3, "_acervo_silenced", False):
        m3.tqdm = quiet(m3.tqdm)
        m3.trange = quiet(m3.trange)
        m3._acervo_silenced = True


def _device() -> str:
    """Determine the device to use for computation."""
    if settings().device != "auto":
        return settings().device
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:                                              # noqa: BLE001
        return "cpu"


class BgeM3:
    """BGE-M3 embedding model implementation."""
    
    def __init__(self, progress: ProgressReporter | None = None):
        self._model = None
        # Loading takes 15-25 s on CPU — worth a line saying so.
        self.progress = progress or NullProgress()
        # FlagEmbedding's model is not thread-safe. The API serves search and
        # ingestion job requests from the same process, so every path that
        # reaches the model — loading included — is serialised here rather
        # than trusting callers to hold a lock of their own. Reentrant so
        # encode_query (which delegates to encode_documents) does not
        # deadlock against itself.
        self._lock = threading.RLock()

    @property
    def loaded(self) -> bool:
        """The model is in memory (it loads on the first encode)."""
        return self._model is not None

    def _load_model(self):
        """Load BGE-M3 on demand and reuse it."""
        if self._model is None:
            from FlagEmbedding import BGEM3FlagModel

            settings().models_dir.mkdir(parents=True, exist_ok=True)
            self.progress.detail(
                f"loading {settings().embedding_model} on {_device()}")
            _silence_flagembedding_bars()
            self._model = BGEM3FlagModel(
                settings().embedding_model,
                use_fp16=_device() == "cuda",
                cache_dir=str(settings().models_dir),
                devices=_device(),
            )
        return self._model

    def encode_documents(self, texts: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]:
        """Batch encode. Returns (dense, sparse) in the same order as input."""
        if not texts:
            return [], []
        with self._lock:
            output = self._load_model().encode(
                texts, batch_size=8, max_length=8192,
                return_dense=True, return_sparse=True, return_colbert_vecs=False,
            )
            dense = [vector.tolist() for vector in output["dense_vecs"]]
            sparse = [_convert_sparse(weights) for weights in output["lexical_weights"]]
            return dense, sparse

    def encode_query(self, text: str) -> tuple[list[float], dict[int, float]]:
        """Encode a single query."""
        with self._lock:
            dense, sparse = self.encode_documents([text])
            return dense[0], sparse[0]


def model():
    """Load BGE-M3 on demand and reuse it (backward compatibility)."""
    global _model
    if _model is None:
        _model = BgeM3()
    return _model


def _convert_sparse(weights: dict) -> dict[int, float]:
    """FlagEmbedding returns {token_id_str: weight}; Qdrant wants {int: float}."""
    return {int(token): float(weight) for token, weight in weights.items() if float(weight) > 0}


def encode_documents(texts: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]:
    """Batch encode. Returns (dense, sparse) in the same order as input."""
    if not texts:
        return [], []
    output = model().encode(
        # 8192 is BGE-M3's native limit. Our windows stay well below this, so
        # the ceiling never bites — it's a safety net, not a performance tweak.
        # Computation cost depends on actual input length, not the ceiling.
        # With 1024 (the previous value) thirteen fragments in this corpus were
        # silently truncated, including the Sun Analogy in 55201/3.f78.
        texts, batch_size=8, max_length=8192,
        return_dense=True, return_sparse=True, return_colbert_vecs=False,
    )
    dense = [vector.tolist() for vector in output["dense_vecs"]]
    sparse = [_convert_sparse(weights) for weights in output["lexical_weights"]]
    return dense, sparse


def encode_query(text: str) -> tuple[list[float], dict[int, float]]:
    """Encode a single query."""
    dense, sparse = encode_documents([text])
    return dense[0], sparse[0]


def point_id(key: str) -> str:
    """'1656:2.1.f3' → deterministic UUID. Re-ingest overwrites, never duplicates."""
    return str(uuid.uuid5(NAMESPACE, key))
