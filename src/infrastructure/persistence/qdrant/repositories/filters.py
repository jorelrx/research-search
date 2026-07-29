"""Filters.py -> Qdrant payload filter. Applied BEFORE the vector search, not after."""
from __future__ import annotations

from qdrant_client import models

from domain.retrieval.filters import Filters


def qdrant_filter(filters: Filters) -> models.Filter | None:
    conditions: list[models.FieldCondition] = []
    if filters.books:
        conditions.append(models.FieldCondition(
            key="book_id", match=models.MatchAny(any=filters.books)))
    if filters.authors:
        conditions.append(models.FieldCondition(
            key="authors", match=models.MatchAny(any=filters.authors)))
    if filters.language:
        conditions.append(models.FieldCondition(
            key="language", match=models.MatchValue(value=filters.language)))
    if filters.role:
        conditions.append(models.FieldCondition(
            key="role", match=models.MatchValue(value=filters.role)))
    if filters.voice:
        conditions.append(models.FieldCondition(
            key="voice", match=models.MatchValue(value=filters.voice)))
    return models.Filter(must=conditions) if conditions else None
