"""Graph edge: a relationship between two nodes. Pure data, no I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .node import Node


@dataclass
class Edge:
    type: str
    start: Node
    end: Node
    properties: dict[str, Any] = field(default_factory=dict)
