"""Idempotent creation of Qdrant collections."""
from __future__ import annotations

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.concept_vector_repository import (
    create_concepts_collection,
)
from infrastructure.persistence.qdrant.repositories.claim_vector_repository import (
    create_claims_collection,
)

_DENSE = models.VectorParams(size=settings().dense_dim, distance=models.Distance.COSINE)


def create_collections() -> list[str]:
    """Create missing collections. Return names created in this run."""
    qd = client()
    existing = {c.name for c in qd.get_collections().collections}
    created: list[str] = []

    if settings().fragments_collection not in existing:
        qd.create_collection(
            collection_name=settings().fragments_collection,
            vectors_config={"dense": _DENSE},
            sparse_vectors_config={
                "sparse": models.SparseVectorParams(
                    modifier=models.Modifier.IDF
                )
            },
        )
        for field, field_type in [
            ("book_id", models.PayloadSchemaType.INTEGER),
            ("work_key", models.PayloadSchemaType.KEYWORD),
            ("authors", models.PayloadSchemaType.KEYWORD),
            ("language", models.PayloadSchemaType.KEYWORD),
            ("role", models.PayloadSchemaType.KEYWORD),
            ("voice", models.PayloadSchemaType.KEYWORD),
        ]:
            qd.create_payload_index(settings().fragments_collection, field, field_schema=field_type)
        created.append(settings().fragments_collection)

    books = settings().books_collection
    if books not in existing:
        # Mirrors `fragments`: half this collection's job is proper names
        # ("plato"), which is sparse work, and half is themes ("estoicismo"),
        # which is dense work. IDF over twenty documents is thin — the sparse
        # half only starts paying as the acervo grows.
        qd.create_collection(
            collection_name=books,
            vectors_config={"dense": _DENSE},
            sparse_vectors_config={
                "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)
            },
        )
        for field, field_type in [
            ("language", models.PayloadSchemaType.KEYWORD),
            ("authors", models.PayloadSchemaType.KEYWORD),
        ]:
            qd.create_payload_index(books, field, field_schema=field_type)
        created.append(books)

    # The concept collection's shape lives next to its only writer.
    if create_concepts_collection(settings().concepts_collection):
        created.append(settings().concepts_collection)

    # So is the claim collection's (spec 6.3, B2).
    if create_claims_collection(settings().claims_collection):
        created.append(settings().claims_collection)

    return created
