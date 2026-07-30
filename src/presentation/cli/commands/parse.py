"""`acervo parse` — parse one Gutenberg book and print/save its structure.

Port of `gutendex_pro/cli.py`, V5-only (the `--v5` flag is gone: V5 is now the
only contract) with the renamed flags from task-2-brief.md: `--arvore`->
`--tree`, `--trechos`->`--samples`, `--sem-cache`->`--no-cache`,
`--idioma`->`--language`.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import requests

from application.parsing.parse_document import ParseDocument
from domain.parsing.book_structure import BookStructure, Division
from infrastructure.gutendex.client import GutendexSource
from infrastructure.parsing.gutenberg_parser import GutenbergParser
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser(
        "parse", help="parse a book and print/save its structure")
    parser.add_argument("reference", nargs="?", default="", help="id or search term")
    parser.add_argument("--id", type=int, help="ebook id")
    parser.add_argument("--language", help="language filter for the search")
    parser.add_argument("--tree", action="store_true", help="print the tree")
    parser.add_argument("--samples", type=int, default=0,
                        help="N paragraphs per node in the tree")
    parser.add_argument("--json", dest="output", help="output .json file")
    parser.add_argument("--no-cache", action="store_true")
    parser.set_defaults(func=run)


def render_tree(structure: BookStructure, max_paragraphs: int = 0) -> str:
    d = structure.diagnostics
    lines = [structure.title + (f": {structure.subtitle}" if structure.subtitle else ""),
             f"  [strategy: {d.strategy} | confidence: {d.confidence:.2f} | "
             f"coverage: {d.text_coverage:.0%}]"]

    def draw(node: Division) -> None:
        extras = [node.type]
        if node.role != "content":
            extras.append(node.role)
        if node.confirmed_by_toc:
            extras.append("✓toc")
        if node.synthetic:
            extras.append("synthetic")
        suffix = f"  ({len(node.paragraphs)}p)" if node.paragraphs else ""
        suffix += f"  [{', '.join(extras)}]"
        suffix += f"  conf={node.confidence:.2f}"
        lines.append("  " * (node.depth + 1) + f"{node.path} • {node.title}" + suffix)
        for p in node.paragraphs[:max_paragraphs]:
            lines.append("  " * (node.depth + 2) + f"· {p.text[:70]}")
        for f in node.divisions:
            draw(f)

    for root in structure.divisions:
        draw(root)
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    reference: Any = args.id if args.id else args.reference
    if not reference:
        print("[error] provide an id or a search term", file=sys.stderr)
        return 2

    source = GutendexSource(cache_dir=None if args.no_cache else ".cache_gutendex")
    parser_ = GutenbergParser()
    use_case = ParseDocument(source=source, parser=parser_)

    with RichProgress() as progress:
        progress.begin_stage(f"fetching and parsing {reference}")
        try:
            book_id = source.resolve_id(reference, language=args.language)
            structure = use_case(book_id)
        except (requests.RequestException, RuntimeError, LookupError) as error:
            print(f"[error] {error}", file=sys.stderr)
            return 1
        finally:
            progress.end_stage()

    if args.tree or not args.output:
        print(render_tree(structure, max_paragraphs=args.samples))
    s = structure.statistics
    print(f"\nfront matter: {s.front_matter_count} | body: {s.chapter_count} ch, "
          f"{s.subchapter_count} subch, {s.section_count} sec | "
          f"back matter: {s.back_matter_count} | {s.paragraph_count} paragraphs | "
          f"{s.footnote_count} footnotes | confidence {structure.diagnostics.confidence:.2f}")
    for warning in structure.diagnostics.warnings:
        print(f"  warning: {warning}")

    if args.output:
        Path(args.output).write_text(
            json.dumps(asdict(structure), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON saved to: {args.output}")
    return 0
