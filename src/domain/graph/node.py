"""Graph node: structural entities (book, author, division, fragment, note, subject).

Pure data, no I/O. `label` is the Neo4j node label; `key` is the value MERGE
matches on inside that label.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Node:
    label: str
    key: str
    properties: dict[str, Any] = field(default_factory=dict)
