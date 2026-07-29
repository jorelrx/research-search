"""GutenbergParser: HTML -> BookStructure. The only DocumentParser implementation.

Port of `gutendex_pro/parser.py` (V5 branch only — V4 is discontinued by this
task, see task-2-brief.md's scope decision) plus the bibliographic-metadata
half of `gutendex_pro/cliente.py::_novo`/`montar_livro_v5` (Author/BookStructure
construction from the raw Gutendex API JSON), since `DocumentParser.parse`
receives that JSON as `metadata` and must return a fully populated
`BookStructure` — the source (`GutendexSource`) no longer parses anything
itself.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from bs4 import BeautifulSoup

from domain.parsing.book_structure import Author, BookStructure, Division
from domain.parsing.diagnostics import Diagnostics, Statistics
from domain.parsing.label_rules import ROLES
from domain.parsing.paragraph import Footnote, Paragraph

from .html_utils import (BOILERPLATE_SELECTORS, HEADINGS, _real_headings,
                         _remove_legacy_boilerplate)
from .metadata import extract_header_metadata
from .node import _Node
from .normalise import BASE_CONFIDENCE, normalise
from .strategies import (_build_from_headings, _container_strategy,
                         _pseudo_strategy, _reconcile_with_toc,
                         _remove_h1_from_title, _separator_strategy,
                         _toc_strategy)
from .toc import _toc_inverts_headings, extract_toc

RE_NOTE_LABEL = re.compile(r"^\s*(\[[^\]]{1,5}\]|\(\d{1,4}\)|\d{1,4}[.\)])")

# role -> preferred position, derived once from the ROLES table (front_matter
# | back_matter | any | body) — mirrors the legacy `_POSICAO_PAPEL`.
_POSITION_BY_ROLE: Dict[str, str] = {role: position for role, position, _ in ROLES}


# ===========================================================================
# Bibliographic metadata (raw Gutendex API JSON -> BookStructure skeleton)
# ===========================================================================

def _person_from(d: dict) -> Author:
    name = (d.get("name") or "").strip()
    parts = [p.strip() for p in name.split(",")]
    return Author(name=name,
                 normalized_name=" ".join(reversed(parts)) if len(parts) == 2 else name,
                 birth_year=d.get("birth_year"), death_year=d.get("death_year"))


def _structure_from_metadata(data: dict) -> BookStructure:
    raw_title = (data.get("title") or "").strip()
    title, _, subtitle = raw_title.partition(":")
    book_id = data.get("id", 0)
    return BookStructure(
        id=book_id, title=title.strip() or raw_title, subtitle=subtitle.strip(),
        authors=[_person_from(a) for a in data.get("authors", [])],
        translators=[_person_from(t) for t in data.get("translators", [])],
        languages=data.get("languages", []),
        subjects=sorted(data.get("subjects", [])),
        shelves=sorted(data.get("bookshelves", [])),
        rights="public domain" if data.get("copyright") is False else "verify",
        downloads=data.get("download_count", 0), formats=dict(data.get("formats") or {}),
        url_gutenberg=f"https://www.gutenberg.org/ebooks/{book_id}")


# ===========================================================================
# Tree walking helpers (Division has no navigation methods of its own —
# domain dataclasses are data-only; traversal lives here)
# ===========================================================================

def _iter_divisions(divisions: List[Division]) -> Iterable[Division]:
    for d in divisions:
        yield d
        yield from _iter_divisions(d.divisions)


def _iter_paragraphs(divisions: List[Division]) -> Iterable[Paragraph]:
    for d in _iter_divisions(divisions):
        yield from d.paragraphs


# ===========================================================================
# Footnotes, statistics, confidence
# ===========================================================================

def collect_footnotes(structure: BookStructure) -> List[Footnote]:
    """Extracts footnotes, removes them from the tree, and links each call
    site to the footnote it cites (the `FNanchor_X`<->`Footnote_X` pair)."""
    nodes = list(_iter_divisions(structure.divisions))

    footnotes: List[Footnote] = []
    for p in _iter_paragraphs(structure.divisions):
        if p.type != "note":
            continue
        m = RE_NOTE_LABEL.match(p.text)
        footnotes.append(Footnote(text=p.text, id=p.anchor,
                                  label=(m.group(1) if m else ""),
                                  path=p.path, anchor=p.anchor))
    by_id = {n.id: n for n in footnotes if n.id}

    for node in nodes:
        remaining = [p for p in node.paragraphs if p.type != "note"]
        if len(remaining) != len(node.paragraphs):
            for i, p in enumerate(remaining, start=1):
                p.number = i
                p.path = f"{node.path}.p{i}"
            node.paragraphs = remaining

    for p in _iter_paragraphs(structure.divisions):
        for mark in p.marks:
            if mark.type != "note":
                continue
            note = by_id.get(mark.value)
            if note is not None and p.path not in note.references:
                note.references.append(p.path)
    return footnotes


def compute_statistics(structure: BookStructure) -> Statistics:
    stats = Statistics(footnote_count=len(structure.footnotes))
    for d in structure.divisions:                  # top-level -> front/body/back matter
        position = _POSITION_BY_ROLE.get(d.role, "body")
        if position == "front_matter" or d.role == "title_page":
            stats.front_matter_count += 1
        elif position == "back_matter":
            stats.back_matter_count += 1
        else:
            stats.chapter_count += 1
    for d in _iter_divisions(structure.divisions):  # nested -> subchapters/sections
        if d.depth == 1:
            stats.subchapter_count += 1
        elif d.depth >= 2:
            stats.section_count += 1
        stats.illustration_count += len(d.illustrations)
    all_paragraphs = list(_iter_paragraphs(structure.divisions))
    stats.paragraph_count = len(all_paragraphs)
    stats.word_count = sum(p.word_count for p in all_paragraphs)
    stats.character_count = sum(p.character_count for p in all_paragraphs)
    return stats


def compute_confidence(diagnostics: Diagnostics) -> float:
    """Whole-book confidence from the legacy V4 formula. Superseded, for V5,
    by the per-division average computed in `GutenbergParser.parse` — kept
    here (per the task-2 rename table) for parity with the original
    `calcular_confianca`; not called by the V5 pipeline itself."""
    base = BASE_CONFIDENCE.get(diagnostics.strategy, 0.2)
    if diagnostics.toc_entries:
        base += 0.05 * (diagnostics.toc_entries_found / diagnostics.toc_entries)
    base -= min(0.2, 0.02 * diagnostics.synthetic_nodes)
    return round(max(0.0, min(1.0, base)), 2)


def _count_captured_words(nodes: List[Division]) -> int:
    """Sums words in paragraphs + titles across the whole tree."""
    total = 0
    for node in nodes:
        total += sum(p.word_count for p in node.paragraphs)
        if node.title and not node.synthetic:
            total += len(node.title.split())
        total += _count_captured_words(node.divisions)
    return total


def _coverage(nodes: List[Division], body_words: int,
             warnings: List[str]) -> Tuple[int, float]:
    captured = _count_captured_words(nodes)
    coverage = round(captured / body_words, 3) if body_words else 1.0
    if coverage < 0.9 and body_words > 200:
        warnings.append(f"low text coverage ({coverage:.0%}): "
                        f"{captured}/{body_words} words captured — "
                        f"content possibly dropped (verse/table/apparatus?)")
    return captured, coverage


# ===========================================================================
# Pipeline
# ===========================================================================

class GutenbergParser:
    """Implements `domain.parsing.ports.DocumentParser`."""

    def parse(self, html: str, metadata: dict[str, Any]) -> BookStructure:
        structure = _structure_from_metadata(metadata)

        soup = BeautifulSoup(html, "lxml")
        warnings: List[str] = []

        header_metadata = extract_header_metadata(soup)
        for selector in BOILERPLATE_SELECTORS:
            for el in soup.select(selector):
                el.decompose()

        body = soup.body or soup
        _remove_legacy_boilerplate(body)

        toc_entries, toc_blocks = extract_toc(body)
        for el in toc_blocks:
            el.decompose()

        # Coverage denominator: visible words of the body, already without
        # boilerplate or toc. Measured here because the strategies ahead
        # mutate the tree.
        body_words = len(body.get_text(" ", strip=True).split())

        strategy = ""
        result: Optional[Tuple[List[Paragraph], List[_Node]]] = None

        # The toc only guides segmentation when it is clearly better than the
        # tags: headings nearly absent, or headings that invert the real
        # chapters (toc anchors on a level below the top). When the document
        # has coherent headings, they win and the toc only confirms titles.
        n_headings = len(_real_headings(body))
        if toc_entries and (n_headings < 2
                            or _toc_inverts_headings(body, toc_entries)):
            result = _toc_strategy(body, toc_entries, warnings)
            if result:
                strategy = "toc"
        elif toc_entries:
            warnings.append(f"coherent headings ({n_headings}): toc used only "
                            f"to confirm titles ({len(toc_entries)} entries)")

        if result is None:
            _remove_h1_from_title(body, warnings)
            if len(_real_headings(body)) >= 2:
                strategy = "headings"
            elif _container_strategy(body, warnings):
                strategy = "containers"
            elif _pseudo_strategy(body, warnings):
                strategy = "pseudo"
            elif _separator_strategy(body, warnings):
                strategy = "separators"
            else:
                strategy = "document"
            result = _build_from_headings(body)
            if toc_entries:
                _reconcile_with_toc(result[1], toc_entries, warnings)

        preamble, roots = result
        levels = sorted({int(h.name[1]) for h in body.find_all(HEADINGS)})

        divisions = normalise(preamble, roots, strategy, warnings)
        captured, coverage = _coverage(divisions, body_words, warnings)

        diagnostics = Diagnostics(
            strategy=strategy,
            html_levels=[f"h{n}" for n in levels],
            toc_entries=len(toc_entries),
            toc_entries_found=sum(1 for x in toc_entries if x.found_in_text),
            body_words=body_words,
            captured_words=captured,
            text_coverage=coverage,
            warnings=warnings)
        all_divisions = list(_iter_divisions(divisions))
        diagnostics.synthetic_nodes = sum(1 for d in all_divisions if d.synthetic)
        diagnostics.confidence = round(
            sum(d.confidence for d in divisions) / len(divisions), 2
        ) if divisions else 0.0

        structure.original_toc = toc_entries
        structure.divisions = divisions
        structure.diagnostics = diagnostics

        for key, value in header_metadata.items():
            if value:
                setattr(structure, key, value)

        structure.footnotes = collect_footnotes(structure)
        structure.statistics = compute_statistics(structure)

        if not structure.publisher:
            structure.publisher = "Project Gutenberg (digital edition)"
        return structure
