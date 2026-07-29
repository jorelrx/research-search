"""Shared type aliases."""
from __future__ import annotations

from typing import TypedDict


DenseVector = list[float]
SparseVector = dict[int, float]


class SparseVectorDict(TypedDict):
    """Sparse vector as a typed dictionary."""
    indices: list[int]
    values: list[float]
