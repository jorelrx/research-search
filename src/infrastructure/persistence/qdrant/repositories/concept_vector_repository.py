"""Concept label vectors: one dense point per concept, keyed by its id.

The text embedded is the label in both languages ("Duration — duração"), never
a quote: resolution asks whether two labels name the same notion, and a quote
would pull in what the passage is about instead. Each point carries a
fingerprint of that text, so `sync` re-encodes only what changed.
"""
from __future__ import annotations

import hashlib
import math

from qdrant_client import models

from domain.annotation.resolution import ConceptLabel
from domain.embeddings.ports import EmbeddingModel
from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from shared.exceptions import ZeroDenseVector

_SCROLL_PAGE = 256
_ENCODE_BATCH = 64


def label_text(label: ConceptLabel) -> str:
    return " — ".join(part for part in (label.label_en.strip(), label.label_pt.strip())
                      if part)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def create_concepts_collection(name: str) -> bool:
    """Creates the collection when missing; True if it did. Dense only: a
    label is a few words, and sparse matching on those would only repeat what
    the normalised key already resolves."""
    qd = client()
    if qd.collection_exists(name):
        return False
    qd.create_collection(
        collection_name=name,
        vectors_config={"dense": models.VectorParams(
            size=settings().dense_dim, distance=models.Distance.COSINE)})
    return True


class ConceptVectorRepository:
    """Implements domain.annotation.ports.ConceptNeighbours and
    domain.annotation.ports.ConceptVectorIndex."""

    def __init__(self, embedder: EmbeddingModel, collection: str | None = None) -> None:
        self.embedder = embedder
        self._collection = collection

    @property
    def collection(self) -> str:
        return self._collection or settings().concepts_collection

    def _stored(self) -> dict[int, str]:
        """concept id -> fingerprint of the text its point was encoded from."""
        stored: dict[int, str] = {}
        offset = None
        while True:
            points, offset = client().scroll(
                collection_name=self.collection, limit=_SCROLL_PAGE, offset=offset,
                with_payload=["fp"], with_vectors=False)
            stored.update({int(p.id): (p.payload or {}).get("fp", "") for p in points})
            if offset is None:
                return stored

    def sync(self, labels: list[ConceptLabel]) -> int:
        create_concepts_collection(self.collection)
        stored = self._stored()
        texts = {label.id: label_text(label) for label in labels}
        stale = [label for label in labels
                 if stored.get(label.id) != _fingerprint(texts[label.id])]
        for start in range(0, len(stale), _ENCODE_BATCH):
            batch = stale[start:start + _ENCODE_BATCH]
            dense, _sparse = self.embedder.encode_documents([texts[l.id] for l in batch])
            for label, vector in zip(batch, dense):
                if not any(vector):
                    raise ZeroDenseVector(
                        f"concept {label.id} ({texts[label.id]!r}): the embedder "
                        f"returned a dense vector of zero norm. Refusing to write it.")
            client().upsert(
                collection_name=self.collection, wait=True,
                points=[models.PointStruct(
                    id=label.id, vector={"dense": vector},
                    payload={"key": label.key, "fp": _fingerprint(texts[label.id])})
                    for label, vector in zip(batch, dense)])
        gone = sorted(set(stored) - set(texts))
        if gone:
            client().delete(collection_name=self.collection, wait=True,
                            points_selector=models.PointIdsList(points=gone))
        return len(stale)

    def neighbours(self, concept_id: int, k: int,
                   min_score: float) -> list[tuple[int, float]]:
        found = client().query_points(
            collection_name=self.collection, query=concept_id, using="dense",
            limit=k + 1, score_threshold=min_score, with_payload=False).points
        return [(int(p.id), float(p.score)) for p in found
                if int(p.id) != concept_id][:k]

    def similarity(self, pairs: list[tuple[int, int]]) -> dict[tuple[int, int], float]:
        if not pairs:
            return {}
        ids = sorted({i for pair in pairs for i in pair})
        vectors: dict[int, list[float]] = {}
        for start in range(0, len(ids), _SCROLL_PAGE):
            points = client().retrieve(
                collection_name=self.collection, ids=ids[start:start + _SCROLL_PAGE],
                with_vectors=["dense"], with_payload=False)
            for p in points:
                vector = p.vector["dense"] if isinstance(p.vector, dict) else p.vector
                vectors[int(p.id)] = list(vector)
        return {(a, b): _cosine(vectors[a], vectors[b])
                if a in vectors and b in vectors else 0.0 for a, b in pairs}

    def nearest(self, vector: list[float], limit: int, min_score: float,
                offset: int = 0) -> list[tuple[int, float]]:
        found = client().query_points(
            collection_name=self.collection, query=list(vector), using="dense",
            limit=limit, offset=offset, score_threshold=min_score,
            with_payload=False).points
        return [(int(p.id), float(p.score)) for p in found]
