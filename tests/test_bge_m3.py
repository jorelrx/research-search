"""BgeM3 must serialise its own access to the underlying model.

FlagEmbedding does not declare itself thread-safe, and one process now serves
both the job worker and every search request off the same instance. The lock
used to live at the call sites (`presentation/api/handlers.py`'s
`encode_lock`), which left `/search` and `/books/search` completely
unprotected and serialised whole jobs rather than individual encode calls.
It now lives inside `BgeM3` itself, so it protects every caller for free and
only holds for the duration of the actual model call.
"""
from __future__ import annotations

import threading
import time

from infrastructure.embeddings.bge_m3 import BgeM3


class _Vector(list):
    """A plain list quacks like everything BgeM3 needs except `.tolist()`,
    which is how it converts numpy arrays back to plain floats."""

    def tolist(self):
        return list(self)


class SlowFakeModel:
    """Stands in for BGEM3FlagModel. Records whether two calls ever overlapped."""

    def __init__(self) -> None:
        self.active = 0
        self.max_concurrent = 0
        self._guard = threading.Lock()

    def encode(self, texts, **kwargs):
        with self._guard:
            self.active += 1
            self.max_concurrent = max(self.max_concurrent, self.active)
        time.sleep(0.05)
        with self._guard:
            self.active -= 1
        return {
            "dense_vecs": [_Vector([0.0]) for _ in texts],
            "lexical_weights": [{} for _ in texts],
        }


def _embedder() -> tuple[BgeM3, SlowFakeModel]:
    embedder = BgeM3()
    fake = SlowFakeModel()
    embedder._model = fake  # bypass _load_model: no real weights in a unit test
    return embedder, fake


def test_concurrent_encode_documents_calls_are_serialised() -> None:
    embedder, fake = _embedder()
    threads = [threading.Thread(target=embedder.encode_documents, args=(["hi"],))
               for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert fake.max_concurrent == 1


def test_encode_query_does_not_deadlock_against_its_own_lock() -> None:
    """encode_query delegates to encode_documents on the same instance — the
    lock must be reentrant or this call never returns."""
    embedder, _ = _embedder()

    dense, sparse = embedder.encode_query("hello")

    assert dense == [0.0]
    assert sparse == {}


def test_search_and_ingest_style_calls_never_overlap() -> None:
    """Mixed encode_query (search) and encode_documents (ingest) calls on the
    same instance must still serialise against each other."""
    embedder, fake = _embedder()

    def do_query():
        embedder.encode_query("what is the soul")

    def do_documents():
        embedder.encode_documents(["a fragment", "another fragment"])

    threads = [threading.Thread(target=do_query) for _ in range(3)]
    threads += [threading.Thread(target=do_documents) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert fake.max_concurrent == 1
