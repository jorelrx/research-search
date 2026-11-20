"""Segmentation cascade: toc -> headings -> containers -> pseudo -> separators.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple

from bs4 import BeautifulSoup, NavigableString
from bs4.element import Tag

from domain.parsing.book_structure import Illustration, TocEntry
from domain.parsing.label_rules import _normalize, plain_heading_level, strip_accents
from domain.parsing.paragraph import Paragraph

from .html_utils import (CONTENT_BLOCKS, HEADINGS, RE_TITLE_CLASS, RE_TOC_TITLE,
                         _anchor_of, _classes, _is_verse_container, _epub_type,
                         _real_headings, _paragraph_of, _text)
from .node import _Node


def _is_capturable_block(el: Tag) -> bool:
    return el.name in CONTENT_BLOCKS or _is_verse_container(el)


def _inside_block(el: Tag, body: Tag) -> bool:
    """True if el is nested inside another capturable block (avoids double capture)."""
    for p in el.parents:
        if p is body:
            return False
        if isinstance(p, Tag) and _is_capturable_block(p):
            return True
    return False


# --- toc strategy ------------------------------------------------------------

def _toc_strategy(body: Tag, entries: List[TocEntry], warnings: List[str],
                  matched_ids: Set[int]) -> Optional[Tuple[List[Paragraph], List[_Node]]]:
    """Segments the document by the TOC anchors; hierarchy = TOC level."""
    if len(entries) < 3:
        return None

    # position of each element in the document
    position: Dict[int, int] = {}
    for i, el in enumerate(body.descendants):
        if isinstance(el, Tag):
            position[id(el)] = i

    def target_of(anchor: str) -> Tuple[Optional[Tag], bool]:
        """Returns (marker_element, marker_text_is_content)."""
        el = body.find(id=anchor)
        if el is not None:
            return el, False
        a = body.find("a", attrs={"name": anchor})
        if a is None:
            return None, False
        # empty <a name> inside a paragraph: the paragraph is content of the division
        if not a.get_text(strip=True):
            parent = a.find_parent(list(CONTENT_BLOCKS))
            if parent is not None:
                return parent, True
        return a, False

    markers: List[Tuple[int, TocEntry, Tag, bool]] = []
    for entry in entries:
        el, marker_is_content = target_of(entry.anchor)
        if el is not None and id(el) in position:
            matched_ids.add(id(entry))
            markers.append((position[id(el)], entry, el, marker_is_content))

    matched_order = [m[1].anchor for m in markers]
    rate = len(markers) / len(entries)
    if rate < 0.6:
        warnings.append(f"toc discarded as guide: only {len(markers)} of "
                        f"{len(entries)} anchors found in the text")
        return None
    markers.sort(key=lambda t: t[0])
    if [m[1].anchor for m in markers] != matched_order:
        warnings.append("toc discarded as guide: anchors out of order in the text")
        return None
    content_by_node: Dict[int, bool] = {}

    # nodes in document order, hierarchy from the TOC level
    roots: List[_Node] = []
    stack: List[_Node] = []
    nodes_by_position: List[Tuple[int, _Node]] = []
    for pos, entry, el, marker_is_content in markers:
        # The TOC's curated title is the primary source. The element's own
        # text only counts if the element is "small" (a heading or marker),
        # never a container with the whole chapter inside nor a content
        # paragraph.
        local_title = ""
        is_container = el.find(list(CONTENT_BLOCKS)) is not None and \
            el.name not in CONTENT_BLOCKS
        if marker_is_content:
            pass                                   # title stays the TOC's
        elif el.name in set(HEADINGS) or (not is_container and
                                          len(el.get_text(strip=True)) <= 120):
            local_title = _text(el)
        elif is_container:
            first = el.find(list(HEADINGS) + ["p"])
            if first is not None and len(first.get_text(strip=True)) <= 90 and (
                    first.name in set(HEADINGS) or _looks_like_title(first)):
                local_title = _text(first)
        node = _Node(rank=entry.level, tag=el.name,
                    raw_title=entry.title or local_title,
                    anchor=entry.anchor, classes=_classes(el), synthetic=False,
                    epub_type=_epub_type(el), toc_title=entry.title)
        while stack and stack[-1].rank >= node.rank:
            stack.pop()
        (stack[-1].children if stack else roots).append(node)
        stack.append(node)
        nodes_by_position.append((pos, node))
        content_by_node[id(el)] = marker_is_content

    # distribute the content blocks among the markers
    preamble: List[Paragraph] = []
    marker_ids = {id(el) for _, _, el, _ in markers}

    # headings before the first marker (title page: title, author,
    # publisher...) become preamble paragraphs, so they neither vanish nor
    # pollute the chapters
    first_pos = markers[0][0]
    for h in body.find_all(HEADINGS):
        if h.get("data-synthetic") or id(h) not in position:
            continue
        if position[id(h)] >= first_pos:
            break
        h_text = _normalize(_text(h).replace("\n", " "))
        if h_text:
            preamble.append(Paragraph(number=0, path="", text=h_text,
                                      type="text", anchor=h.get("id", ""),
                                      word_count=len(h_text.split()),
                                      character_count=len(h_text)))

    def owner_of(block_pos: int) -> Optional[_Node]:
        current = None
        for pos, node in nodes_by_position:
            if pos <= block_pos:
                current = node
            else:
                break
        return current

    for el in body.descendants:
        if not isinstance(el, Tag) or not _is_capturable_block(el):
            continue
        if id(el) not in position:
            continue
        # skip blocks nested inside another content or verse block
        if _inside_block(el, body):
            continue
        # the element that IS the marker: if it's a short title, skip it; if
        # it's a paragraph with an <a name> inside, it's content of the
        # division that starts there
        if id(el) in marker_ids and not content_by_node.get(id(el)) \
                and len(el.get_text(strip=True)) <= 120:
            continue
        # skip paragraphs that are the division's visual title
        if _looks_like_title(el) and len(el.get_text(strip=True)) <= 90:
            title_owner = owner_of(position[id(el)])
            if title_owner is not None and _normalize(_text(el).replace("\n", " ")) in (
                    _normalize(title_owner.raw_title.replace("\n", " ")),
                    _normalize(title_owner.toc_title)):
                continue
        owner = owner_of(position[id(el)])
        par = _paragraph_of(el, owner.illustrations if owner else None)
        if par is None:
            continue
        # orphaned TOC label ("CONTENTS", "ÍNDICE") left over from removal
        if owner is None and RE_TOC_TITLE.match(strip_accents(par.text)) \
                and par.word_count <= 5:
            continue
        (owner.blocks if owner else preamble).append(par)

    warnings.append(f"segmentation guided by the book's own table of contents: "
                    f"{len(markers)}/{len(entries)} anchors found")
    return preamble, roots


# --- headings strategy (with toc reconciliation) -----------------------------

def _remove_h1_from_title(body: Tag, warnings: List[str]) -> None:
    h1s = body.find_all("h1")
    if len(h1s) == 1 and len(_real_headings(body)) > 1:
        h1s[0].decompose()
        warnings.append("single h1 treated as the book title, not as a division")


def _build_from_headings(body: Tag) -> Tuple[List[Paragraph], List[_Node]]:
    levels = sorted({int(h.name[1]) for h in body.find_all(HEADINGS)})
    rank_of = {n: i for i, n in enumerate(levels)}
    preamble: List[Paragraph] = []
    roots: List[_Node] = []
    stack: List[_Node] = []

    def open_(el: Tag) -> None:
        rank = rank_of.get(int(el.name[1]))
        if rank is None:
            return
        node = _Node(rank=rank, tag=el.name, raw_title=_text(el), anchor=_anchor_of(el),
                    classes=_classes(el), synthetic=bool(el.get("data-synthetic")),
                    epub_type=_epub_type(el))
        while stack and stack[-1].rank >= rank:
            stack.pop()
        (stack[-1].children if stack else roots).append(node)
        stack.append(node)

    def walk(tag_node: Tag) -> None:
        for child in tag_node.children:
            if isinstance(child, NavigableString) or not isinstance(child, Tag):
                continue
            if child.name in HEADINGS:
                open_(child)
            elif child.name in CONTENT_BLOCKS or _is_verse_container(child):
                target = stack[-1] if stack else None
                par = _paragraph_of(child, target.illustrations if target else None)
                if par is not None:
                    (target.blocks if target else preamble).append(par)
            elif child.name == "img":
                if stack:
                    stack[-1].illustrations.append(
                        Illustration(src=child.get("src", ""), alt=child.get("alt", "")))
            else:
                walk(child)

    walk(body)
    return preamble, roots


def _reconcile_with_toc(roots: List[_Node], entries: List[TocEntry],
                        warnings: List[str], matched_ids: Set[int]) -> int:
    """Confirms/corrects node titles using the TOC anchors."""
    by_anchor = {e.anchor: e for e in entries if e.anchor}
    confirmed = 0

    def visit(node: _Node) -> None:
        nonlocal confirmed
        entry = by_anchor.get(node.anchor)
        if entry:
            matched_ids.add(id(entry))
            node.toc_title = entry.title
            confirmed += 1
        for f in node.children:
            visit(f)

    for r in roots:
        visit(r)
    if entries and confirmed:
        warnings.append(f"{confirmed} divisions confirmed by the book's table of contents")
    return confirmed


# --- fallbacks ----------------------------------------------------------------

def _container_strategy(body: Tag, warnings: List[str]) -> bool:
    selector = ("div.chapter, section.chapter, div.chap, div[class*=chapter], "
               "section[class*=chapter], div.section, div[class*=division], "
               "section[epub\\:type*=chapter], section[epub\\:type*=part]")
    containers = [c for c in body.select(selector) if c.get_text(strip=True)]
    if len(containers) < 3:
        return False
    identities = {id(c) for c in containers}
    for c in containers:
        depth = sum(1 for p in c.parents if id(p) in identities)
        h = BeautifulSoup("", "lxml").new_tag(f"h{min(2 + depth, 6)}")
        h["data-synthetic"] = "1"
        if c.get("id"):
            h["id"] = c["id"]
        c.insert(0, h)
    warnings.append(f"no headings: split by {len(containers)} containers")
    return True


def _looks_like_title(el: Tag) -> bool:
    text = el.get_text(" ", strip=True)
    if not (0 < len(text) <= 90) or len(text.split()) > 14:
        return False
    if RE_TITLE_CLASS.search(" ".join(_classes(el))):
        return True
    if el.get("align") == "center" and len(text.split()) <= 10:
        return True
    children = [c for c in el.children if isinstance(c, Tag)]
    if children and all(c.name in {"b", "strong", "big", "span", "a", "i", "em"} for c in children):
        no_tags = "".join(c.get_text(" ", strip=True) for c in children)
        return bool(no_tags) and _normalize(no_tags) == _normalize(text)
    return False


def _plain_heading_level(el: Tag) -> Optional[int]:
    """Level of a heading written as a bare paragraph — see
    domain.parsing.label_rules.plain_heading_level. Only a `<p>` qualifies,
    and only one with no block of its own inside."""
    if el.name != "p" or el.find(list(CONTENT_BLOCKS)):
        return None
    return plain_heading_level(el.get_text(" ", strip=True))


def _is_prose(el: Tag) -> bool:
    """What ends a contents list: a sentence, or a paragraph too long to be
    an entry. A long entry that lists sub-sections ("a. … b. … c. …") is
    neither, and must not split the list in two."""
    text = el.get_text(" ", strip=True)
    return bool(re.search(r"[.!?]$", text)) or len(text.split()) > 40


def _drop_contents_runs(sequence: List[Tuple[Tag, Optional[int]]]) -> Set[int]:
    """Ids of promoted paragraphs that are a contents list, not headings.

    A contents list written as paragraphs is a run of titles with no prose
    between them, each repeated later where its chapter really starts.
    Promoted, it would open one empty division per entry.
    """
    dropped: Set[int] = set()
    runs: List[List[Tag]] = [[]]
    for el, level in sequence:
        if level is not None:
            runs[-1].append(el)
        elif runs[-1] and _is_prose(el):
            runs.append([])

    def key(el: Tag) -> str:
        # The list and the body disagree on spacing ("Gewißheit;oder").
        return re.sub(r"\W+", "", el.get_text("", strip=True)).lower()

    order = {id(el): i for i, (el, _) in enumerate(sequence)}
    # An entry appears twice: once in the list, once where its chapter starts.
    # A line that recurs more often is a refrain, not a contents entry.
    counts: Dict[str, int] = {}
    for el, level in sequence:
        if level is not None:
            counts[key(el)] = counts.get(key(el), 0) + 1

    def repeats_later(el: Tag) -> bool:
        if counts.get(key(el)) != 2:
            return False
        start = order[id(el)] + 1
        return any(level is not None and key(other) == key(el)
                   for other, level in sequence[start:])

    for run in runs:
        repeats = [repeats_later(el) for el in run]
        if True not in repeats:
            continue
        # The run may end in the first real heading, right where the list
        # stops: only the stretch up to the last repeated entry is the list.
        last = len(repeats) - 1 - repeats[::-1].index(True)
        listing = run[:last + 1]
        if len(listing) >= 3 and sum(repeats[:last + 1]) >= 0.6 * len(listing):
            dropped.update(id(el) for el in listing)
    return dropped


def _pseudo_strategy(body: Tag, warnings: List[str]) -> bool:
    blocks = body.find_all(["p", "div"])
    candidates = [el for el in blocks if el.name == "p" or not el.find(["p", "div"])]
    candidates = [el for el in candidates if el.get_text(strip=True)]

    styled = {id(el) for el in candidates if _looks_like_title(el)}
    worded = {id(el): _plain_heading_level(el) for el in candidates}

    def attempt(use_styled: bool):
        sequence: List[Tuple[Tag, Optional[int]]] = [
            (el, 2 if use_styled and id(el) in styled else worded[id(el)])
            for el in candidates]
        dropped = _drop_contents_runs(sequence)
        titles = [(el, level) for el, level in sequence
                  if level is not None and id(el) not in dropped]
        if not (2 < len(titles) <= 2000) or len(titles) > 0.5 * max(len(candidates), 1):
            return None
        plain = sum(1 for el, _ in titles if not (use_styled and id(el) in styled))
        return titles, dropped, plain

    # Styling first, as always. When "styled" is nearly every line — HTML
    # exported from Word wraps all text in <span> — it says nothing, and only
    # the paragraphs whose wording is a title are left to trust.
    result = attempt(use_styled=True) or attempt(use_styled=False)
    if result is None:
        return False
    titles, dropped, plain = result
    for el, level in titles:
        el.name = f"h{level}"
        # Promoted, not invented: the title is the book's own text, so the
        # division is not `synthetic` and its title counts as captured.
        el["data-promoted"] = "1"
    warnings.append(f"no headings: {len(titles)} paragraphs promoted to title"
                    + (f" ({plain} plain, recognised by their wording)" if plain else ""))
    if dropped:
        warnings.append(f"{len(dropped)} title paragraphs kept as text: a contents "
                        f"list repeated where the chapters start")
    return True


def _separator_strategy(body: Tag, warnings: List[str]) -> bool:
    hrs = body.find_all("hr")
    if not (2 < len(hrs) <= 500):
        return False
    for hr in hrs:
        hr.name = "h2"
        hr["data-synthetic"] = "1"
        hr.string = ""
    warnings.append(f"no headings: split by {len(hrs)} <hr> separators")
    return True
