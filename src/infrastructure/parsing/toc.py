"""Capture of the book's own published table of contents and inverted-TOC detection.

Port of `gutendex_pro/indice.py`.
"""
from __future__ import annotations

import copy
import re
from typing import List, Optional, Tuple

from bs4.element import Tag

from domain.parsing.book_structure import TocEntry
from domain.parsing.label_rules import RE_ROMAN_OR_NUMBER_ONLY, _clean, strip_accents

from .html_utils import HEADINGS, RE_TOC_TITLE, _classes, _real_headings


def _is_page(text: str) -> bool:
    """True if the text is only a number (roman or arabic) — a page label."""
    clean = re.sub(r"\s+", "", text)
    return bool(clean) and RE_ROMAN_OR_NUMBER_ONLY.match(clean) is not None


def _list_depth(a: Tag, block: Tag) -> int:
    """Level of a TOC entry from <ul>/<ol> nesting or a toc-level-N class."""
    m = re.search(r"toc[\-_]?level[\-_]?(\d)", " ".join(
        _classes(a) + (_classes(a.parent) if isinstance(a.parent, Tag) else [])))
    if m:
        return int(m.group(1))
    depth = 0
    for p in a.parents:
        if p is block:
            break
        if isinstance(p, Tag) and p.name in {"ul", "ol"}:
            depth += 1
    return depth


def _entries_of_block(block: Tag) -> List[TocEntry]:
    """Extracts (title, anchor, level) from a TOC <table>/<ul>/<ol>.

    The anchor is the row's first internal link. The title is the row text
    minus page-number cells/links (cells/links that are just a number), with
    fallback to the link's own text.
    """
    entries: List[TocEntry] = []
    rows = block.find_all(["tr", "li"])
    if rows:
        base: Optional[int] = None
        for row in rows:
            links = row.find_all("a", href=re.compile(r"^#"))
            if not links:
                continue
            anchor = links[0]["href"].lstrip("#")
            if row.name == "tr":
                cells = row.find_all(["td", "th"], recursive=False)
                title = _clean(" ".join(
                    c.get_text(" ", strip=True) for c in cells
                    if not _is_page(c.get_text(" ", strip=True))))
                level = 1
            else:  # <li>: its own text, without the nested sublists
                clone = copy.copy(row)
                for sub in clone.find_all(["ul", "ol"]):
                    sub.decompose()
                title = _clean(clone.get_text(" ", strip=True))
                depth = _list_depth(links[0], block)
                if base is None:
                    base = depth
                level = max(1, depth - base + 1)
            if not title:
                title = _clean(links[0].get_text(" ", strip=True))
            if title:
                entries.append(TocEntry(title=title, anchor=anchor, level=level))
    else:
        for a in block.find_all("a", href=re.compile(r"^#")):
            title = _clean(a.get_text(" ", strip=True))
            if title:
                entries.append(TocEntry(title=title,
                                        anchor=a["href"].lstrip("#"), level=1))
    return entries


def _internal_links(el: Tag) -> int:
    return len(el.find_all("a", href=re.compile(r"^#")))


def extract_toc(body: Tag) -> Tuple[List[TocEntry], List[Tag]]:
    """
    Locates the published table of contents (even in a <table> sibling of a
    heading) and returns the entries with level. The second value holds the
    elements to remove from the tree (the TOC block and, when present, the
    heading that titles it).
    """
    candidates: List[Tuple[Tag, Optional[Tag]]] = []  # (list_or_table_block, heading)

    # 1. explicit TOC containers
    for c in body.select("#pg-toc, .toc, #toc, nav, .contents, #contents, "
                         "[epub\\:type=toc]"):
        if isinstance(c, Tag):
            candidates.append((c, None))

    # 2. TOC heading ("Contents"/"Índice"/...) + table/list in the siblings
    if not candidates:
        for h in body.find_all(HEADINGS):
            if not RE_TOC_TITLE.match(strip_accents(h.get_text(" ", strip=True))):
                continue
            for sib in h.find_next_siblings():
                if not isinstance(sib, Tag):
                    continue
                if sib.name in HEADINGS:
                    break
                block = sib if sib.name in {"table", "ul", "ol"} \
                    else sib.find(["table", "ul", "ol"])
                if block is not None and _internal_links(block) >= 2:
                    candidates.append((block, h))
                    break
            if candidates:
                break

    # 3. "naked" list/table: most of the text is internal links (#...)
    if not candidates:
        for block in body.find_all(["ul", "ol", "table"]):
            if block.find_parent(["ul", "ol", "table"]) is not None:
                continue
            if _internal_links(block) < 3:
                continue
            total = len(block.get_text("", strip=True)) or 1
            from_links = sum(len(a.get_text("", strip=True))
                             for a in block.find_all("a", href=re.compile(r"^#")))
            if from_links / total >= 0.5:
                candidates.append((block, None))
                break

    for block, heading in candidates:
        entries = _entries_of_block(block)
        # a TOC titled by an explicit heading ("Contents"/"Índice") is trusted
        # already with 2 entries; a "naked" block requires 3 to avoid a false
        # positive
        if len(entries) < (2 if heading is not None else 3):
            continue
        remove: List[Tag] = [block]
        # if the block is wrapped in a container that only holds the TOC
        # (div.center>table), remove the whole container
        parent = block.parent
        if isinstance(parent, Tag) and parent is not body and parent.name != "body" \
                and _internal_links(parent) == _internal_links(block):
            remove = [parent]
        if heading is not None:
            remove.append(heading)
        return entries, remove
    return [], []


def _toc_inverts_headings(body: Tag, entries: List[TocEntry]) -> bool:
    """
    True when the TOC anchors fall, uniformly, on a single heading level that
    sits BELOW the document's shallowest level — a sign that tag depth
    inverted the real chapters (e.g. a chapter in <h5> with its title in <h4>
    right above). In that case the TOC should guide segmentation.
    """
    levels: List[int] = []
    for e in entries:
        el = body.find(id=e.anchor) or body.find("a", attrs={"name": e.anchor})
        if el is None:
            continue
        h = el if el.name in HEADINGS else el.find_parent(HEADINGS)
        if h is not None:
            levels.append(int(h.name[1]))
    if not entries or len(levels) < 0.8 * len(entries):
        return False
    if len(set(levels)) != 1:
        return False
    all_levels = sorted({int(h.name[1]) for h in _real_headings(body)})
    return bool(all_levels) and levels[0] > all_levels[0]
