"""Idempotent creation of Qdrant collections."""
from __future__ import annotations

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client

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

    divisions = settings().divisions_collection
    if divisions not in existing:
        qd.create_collection(collection_name=divisions, vectors_config={"dense": _DENSE})
        qd.create_payload_index(
            divisions, "book_id", field_schema=models.PayloadSchemaType.INTEGER
        )
        created.append(divisions)

    return created
