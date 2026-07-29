"""Qdrant connection. Connects, nothing else."""
from __future__ import annotations

from qdrant_client import QdrantClient

from infrastructure.config.settings import settings

_client: QdrantClient | None = None


def client() -> QdrantClient:
    """Single client per process — opening multiple wastes handshake overhead."""
    global _client
    if _client is None:
        _client = QdrantClient(url=settings().qdrant_url, timeout=30)
    return _client


def available() -> tuple[bool, str]:
    """Check if Qdrant is available."""
    try:
        collections = client().get_collections().collections
        return True, f"{len(collections)} collections"
    except Exception as error:                                      # noqa: BLE001
        return False, str(error).strip().splitlines()[0]
