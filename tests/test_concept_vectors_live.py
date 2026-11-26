"""Concept label vectors against the real Qdrant and BGE-M3, in a throwaway
collection so the version's own `concepts_*` is never touched."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.resolution import ConceptLabel
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.concept_vector_repository import (
    ConceptVectorRepository,
)

COLLECTION = "concepts_test_990001"


def _label(id: int, en: str, pt: str) -> ConceptLabel:
    return ConceptLabel(id=id, key=en.lower(), label_en=en, label_pt=pt,
                        books=1, fragments=1, quotes=())


DURATION = _label(1, "Duration", "duração")
REAL = _label(2, "Real duration", "duração real")
HABIT = _label(3, "Habit", "hábito")


@pytest.fixture(scope="module")
def embedder():
    return BgeM3()


@pytest.fixture
def repo(embedder):
    client().delete_collection(COLLECTION)
    yield ConceptVectorRepository(embedder, collection=COLLECTION)
    client().delete_collection(COLLECTION)


def test_sync_is_incremental(repo) -> None:
    assert repo.sync([DURATION, REAL, HABIT]) == 3
    assert repo.sync([DURATION, REAL, HABIT]) == 0
    renamed = ConceptLabel(**{**REAL.__dict__, "label_pt": "duração verdadeira"})
    assert repo.sync([DURATION, renamed, HABIT]) == 1

    assert repo.sync([DURATION, renamed]) == 0
    stored = {int(p.id) for p in client().scroll(COLLECTION, limit=10)[0]}
    assert stored == {1, 2}


def test_neighbours_find_the_variant(repo) -> None:
    repo.sync([DURATION, REAL, HABIT])
    found = dict(repo.neighbours(1, k=8, min_score=0.80))
    assert 1 not in found
    assert found.get(2, 0.0) >= 0.80
    assert 3 not in found


def test_nearest_finds_a_label_from_a_query(repo, embedder) -> None:
    repo.sync([DURATION, HABIT])
    dense, _sparse = embedder.encode_query("duração vivida")
    found = repo.nearest(dense, 3, 0.5)
    assert found[0][0] == DURATION.id
    assert all(score >= 0.5 for _, score in found)
    assert repo.nearest(dense, 3, 0.5, offset=1) == found[1:]


def test_similarity_of_two_labels(repo) -> None:
    repo.sync([DURATION, REAL, HABIT])
    scores = repo.similarity([(1, 2), (1, 3), (1, 404)])
    assert scores[(1, 2)] > scores[(1, 3)]
    assert scores[(1, 404)] == 0.0
    assert repo.similarity([]) == {}
