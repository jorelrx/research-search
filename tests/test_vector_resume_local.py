"""Exercise the real Qdrant adapter against an isolated in-memory collection."""
import uuid

import pytest
from qdrant_client import QdrantClient, models

from application.chunking.slice_windows import SliceWindows
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.fragment import Fragment
from infrastructure.persistence.qdrant.repositories import fragment_vector_repository
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import FragmentVectorRepository


@pytest.fixture
def vectors(monkeypatch):
    client = QdrantClient(":memory:")
    client.create_collection(
        "resume-test", vectors_config={"dense": models.VectorParams(
            size=2, distance=models.Distance.COSINE)},
        sparse_vectors_config={"sparse": models.SparseVectorParams()})
    monkeypatch.setattr(fragment_vector_repository, "client", lambda: client)
    yield client, FragmentVectorRepository(collection="resume-test")
    client.close()


def test_real_adapter_reuses_only_the_same_text_and_model(vectors):
    client, repository = vectors

    class Embedder:
        calls = 0

        def encode_documents(self, texts):
            self.calls += 1
            return [[1.0, 0.5] for _ in texts], [{} for _ in texts]

    model = Embedder()
    store = StoreVectors(repository, model, SliceWindows(WindowPolicy(150, 1)),
                         inventory=repository, model_version="v1")
    fragment = Fragment(book_id=11, path="1.f1", work_key="probe", global_order=0,
                        text="An original passage.", word_count=3)
    assert store([fragment]) == 1
    assert store([fragment]) == 0
    fragment.text = "A corrected passage."
    assert store([fragment]) == 1
    store.model_version = "v2"
    assert store([fragment]) == 1
    assert model.calls == 3
    assert client.count("resume-test").count == 1


def test_deletion_follows_pages_and_preserves_another_book(vectors):
    client, repository = vectors
    points = [models.PointStruct(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"window-{index}")),
        vector={"dense": [1.0, 0.5], "sparse": models.SparseVector(indices=[], values=[])},
        payload={"book_id": 11, "path": "1.f1", "window_index": index + 7})
        for index in range(300)]
    points.append(models.PointStruct(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, "other-book")),
        vector={"dense": [1.0, 0.5], "sparse": models.SparseVector(indices=[], values=[])},
        payload={"book_id": 12, "path": "1.f1"}))
    client.upsert("resume-test", points)
    repository.delete_windows(11, {"1.f1": 300})
    assert client.count("resume-test").count == 1
    remaining, _ = client.scroll("resume-test")
    assert remaining[0].payload["book_id"] == 12
