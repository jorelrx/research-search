"""Parsing diagnostics and structural statistics for a parsed book."""
from __future__ import annotations

from dataclasses import dataclass, field

@dataclass
class Diagnostics:
    """Explains which strategy won and how much the parser trusts the result.

    `text_coverage` = `captured_chars / body_chars`: non-whitespace characters,
    so a script written without spaces is measured like any other. The body
    is the visible text after boilerplate + TOC removal; captured is what the
    acervo keeps — paragraph text, titles taken from the source, and the
    footnotes that have an id (one without is discarded on write). Below ~0.9
    the parser appends a warning — the guard that catches whole-block loss.
    The `_words` pair is the same measure in words, kept for reading.
    """
    strategy: str = ""
    confidence: float = 0.0
    html_levels: list[str] = field(default_factory=list)
    toc_entries: int = 0
    toc_entries_found: int = 0
    synthetic_nodes: int = 0
    body_words: int = 0                 # visible words in the body (no boilerplate/TOC)
    captured_words: int = 0             # words the acervo keeps (same rules as chars)
    body_chars: int = 0                 # visible non-whitespace characters of the body
    captured_chars: int = 0             # non-whitespace characters the acervo keeps
    text_coverage: float = 0.0          # captured_chars / body_chars — below ~0.9 flags loss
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
