"""Entity: a node of the knowledge graph (Layer 2 — spaCy+GLiNER+GLiREL, no LLM).

`type` values are prompted to GLiNER as zero-shot labels (`comum/nlp_local.py`'s
`gliner().predict_entities(text, ENTITY_TYPES, ...)`) — the model is multilingual
and matches by label semantics, so translating the label can change what it
extracts. Kept in Portuguese as DATA (not identifiers) until that is verified
against a real extraction run (see Task 8 report / plan Step 5).
"""
from __future__ import annotations

from dataclasses import dataclass, field

ENTITY_TYPES = ["pessoa", "conceito", "lugar", "obra", "escola"]


@dataclass
class Entity:
    key: str
    canonical_name: str
    type: str
    aliases: list[str] = field(default_factory=list)
