"""Parsing diagnostics and structural statistics for a parsed book."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Diagnostics:
    """Explains which strategy won and how much the parser trusts the result.

    `text_coverage` = `captured_words / body_words` (visible words of the body
    after boilerplate + TOC removal). Below ~0.9 the parser appends a warning
    to `warnings` — the guard that catches whole-block content loss.
    """
    strategy: str = ""
    confidence: float = 0.0
    html_levels: list[str] = field(default_factory=list)
    toc_entries: int = 0
    toc_entries_found: int = 0
    synthetic_nodes: int = 0
    body_words: int = 0                 # visible words in the body (no boilerplate/TOC)
    captured_words: int = 0             # words that made it into the output tree
    text_coverage: float = 0.0          # captured / body — below ~0.9 flags loss
    warnings: list[str] = field(default_factory=list)


@dataclass
class Statistics:
    front_matter_count: int = 0
    chapter_count: int = 0
    subchapter_count: int = 0
    section_count: int = 0
    back_matter_count: int = 0
    paragraph_count: int = 0
    illustration_count: int = 0
    footnote_count: int = 0
    word_count: int = 0
    character_count: int = 0
