"""Collapse of the `_Node` tree into the recursive `Division` list: free depth,
role/origin/confidence per node.

Port of `gutendex_pro/normalizar_v5.py`. V4's `normalizar()` (the fixed 4-level
tree) is not ported — this task discontinues the V4 contract (see
task-2-brief.md's explicit scope decision).
"""
from __future__ import annotations

from typing import Dict, List

from domain.parsing.book_structure import Division
from domain.parsing.label_rules import classify_role, division_type_of, parse_heading
from domain.parsing.paragraph import Paragraph

from .node import _Node


# Same scale as compute_confidence, but applied per division.
BASE_CONFIDENCE: Dict[str, float] = {
    "toc": 0.95, "headings": 0.85, "containers": 0.70,
    "pseudo": 0.50, "separators": 0.40, "document": 0.20,
}


def _synthetic_node_v5(title: str, blocks: List[Paragraph], role: str = "") -> _Node:
    node = _Node(rank=0, tag="", raw_title=title, anchor="", classes=[], synthetic=True,
                forced_role=role)
    node.blocks = blocks
    return node


def _type(label: str, depth: int) -> str:
    type_ = division_type_of(label)
    if type_:
        return type_
    return "chapter" if depth == 0 else "section"


def _origin(node: _Node, strategy: str, confirmed: bool) -> str:
    if node.synthetic or node.forced_role:
        return "synthetic"
    if confirmed:
        return "toc"
    return strategy


def _confidence(base: float, synthetic: bool, confirmed: bool) -> float:
    conf = base
    if synthetic:
        conf -= 0.25
    if confirmed:
        conf = min(1.0, conf + 0.05)
    return round(max(0.0, min(1.0, conf)), 2)


def _build(node: _Node, number: int, prefix: str, depth: int,
          strategy: str, warnings: List[str]) -> Division:
    path = f"{prefix}{number}" if not prefix else f"{prefix}.{number}"
    title, label, detected_number = parse_heading(node.raw_title)
    confirmed = bool(node.toc_title)
    if confirmed:
        toc_t, toc_l, toc_n = parse_heading(node.toc_title)
        title = title or toc_t
        label = label or toc_l
        detected_number = detected_number if detected_number is not None else toc_n
        if not node.raw_title.strip():
            title = toc_t or node.toc_title

    role, _ = classify_role(title, node.classes, node.epub_type)
    if node.forced_role:
        role = node.forced_role

    base = BASE_CONFIDENCE.get(strategy, 0.2)
    synthetic = node.synthetic or not title

    div = Division(
        path=path,
        type=_type(label, depth),
        role=role,
        title=title or f"Division {number}",
        label=label,
        detected_number=detected_number,
        anchor=node.anchor,
        source_tag=node.tag,
        classes=node.classes,
        synthetic=synthetic,
        confirmed_by_toc=confirmed,
        origin=_origin(node, strategy, confirmed),
        confidence=_confidence(base, synthetic, confirmed),
        depth=depth,
        illustrations=node.illustrations,
    )
    for i, p in enumerate(node.blocks, start=1):
        p.number = i
        p.path = f"{path}.p{i}"
    div.paragraphs = node.blocks
    div.divisions = [_build(f, i, path, depth + 1, strategy, warnings)
                     for i, f in enumerate(node.children, start=1)]
    _validate_sequence(div.divisions, warnings)
    return div


def _validate_sequence(siblings: List[Division], warnings: List[str]) -> None:
    """A gap/duplicate in sibling numbering = a heading possibly lost by
    segmentation. Flags it and penalizes the confidence of the affected nodes."""
    numbers = [d.detected_number for d in siblings if d.detected_number is not None]
    if len(numbers) < 2:
        return
    expected = list(range(numbers[0], numbers[0] + len(numbers)))
    if numbers != expected:
        for d in siblings:
            d.confidence = round(max(0.0, d.confidence - 0.1), 2)
        target = siblings[0].path.rsplit(".", 1)[0] or "(top)"
        warnings.append(f"numbering out of sequence at {target}: {numbers} — "
                        f"possible division lost during segmentation")


def normalise(preamble: List[Paragraph], roots: List[_Node], strategy: str,
             warnings: List[str]) -> List[Division]:
    """Returns the single list of top-level divisions (each with its subtree)."""
    while len(roots) == 1 and roots[0].children and not roots[0].blocks:
        warnings.append(f"single root {roots[0].raw_title[:40]!r} unwrapped")
        preamble = preamble + roots[0].blocks
        roots = roots[0].children

    if not roots:
        warnings.append("no divisions: single synthetic division holding the whole text")
        roots = [_synthetic_node_v5("Full text", preamble)]
        preamble = []
    elif len(preamble) >= 2:
        warnings.append(f"{len(preamble)} paragraphs before the first division "
                        f"became the title page (role=title_page)")
        roots = [_synthetic_node_v5("Front matter", preamble, role="title_page")] + roots
    elif preamble:
        roots[0].blocks = preamble + roots[0].blocks

    divisions = [_build(node, i, "", 0, strategy, warnings)
                for i, node in enumerate(roots, start=1)]

    # drop the duplicate table of contents (already captured in original_toc), as in V4
    divisions = [d for d in divisions if not (d.role == "table_of_contents" and not d.divisions)]
    for i, d in enumerate(divisions, start=1):
        if d.path != str(i):
            _repropagate(d, d.path, str(i))
            d.path = str(i)
    _validate_sequence(divisions, warnings)
    return divisions


def _repropagate(div: Division, old: str, new: str) -> None:
    for p in div.paragraphs:
        p.path = new + p.path[len(old):]
    for f in div.divisions:
        f_old = f.path
        f.path = new + f.path[len(old):]
        _repropagate(f, f_old, f.path)
