"""Fragment: the storage unit (Postgres). Pure data, no I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Fragment:
    """Storage unit. Produced by research, consumed by search."""
    book_id: int
    path: str  # "2.1.p3" — universal key across stores
    work_key: str  # "the-republic|plato"
    global_order: int

    text: str  # pure, original spelling — what gets cited
    indexed_text: str  # breadcrumb + text — what becomes vector
    structure: dict[str, Any] = field(default_factory=dict)
    marks: list[dict[str, Any]] = field(default_factory=list)

    breadcrumb: str = ""
    division_path: str = ""
    division_title: str = ""
    anchor: str = ""

    type: str = "paragraph"
    role: str = "content"
    voice: str = "author"
    language: str = "en"
    fts_config: str = "simple"
    authors: list[str] = field(default_factory=list)
    year: int | None = None

    word_count: int = 0
    page: str | None = None
    confidence: float = 0.0
    synthetic_division: bool = False
    indexable: bool = True

    @property
    def key(self) -> str:
        return f"{self.book_id}:{self.path}"
