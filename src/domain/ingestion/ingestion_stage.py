"""Ingestion pipeline stages.

Values stay Portuguese — they are DATA written to the `ingestion` table, and
persisted data stays in Portuguese until the schema itself is translated
(see infrastructure/persistence/legacy_names.py).
"""
from __future__ import annotations

TEXT = "texto"
VECTORS = "vetores"
GRAPH = "grafo"
KNOWLEDGE = "conhecimento"
COMPLETED = "concluido"

OK = "ok"
ERROR = "erro"
