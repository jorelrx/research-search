"""Conexão com o Qdrant. Só conecta."""
from __future__ import annotations

from qdrant_client import QdrantClient

from . import config

_cliente: QdrantClient | None = None


def cliente() -> QdrantClient:
    """Cliente único por processo — abrir vários custa handshake à toa."""
    global _cliente
    if _cliente is None:
        _cliente = QdrantClient(url=config.QDRANT_URL, timeout=30)
    return _cliente


def disponivel() -> tuple[bool, str]:
    try:
        colecoes = cliente().get_collections().collections
        return True, f"{len(colecoes)} coleções"
    except Exception as erro:                                      # noqa: BLE001
        return False, str(erro).strip().splitlines()[0]
