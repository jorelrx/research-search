"""acervo — single entrypoint for the semantic library."""
from __future__ import annotations

import argparse
import sys

from presentation.cli.commands import consolidate as consolidate_command
from presentation.cli.commands import discover as discover_command
from presentation.cli.commands import enrich as enrich_command
from presentation.cli.commands import infra as infra_command
from presentation.cli.commands import ingest as ingest_command
from presentation.cli.commands import list_books as list_command
from presentation.cli.commands import parse as parse_command
from presentation.cli.commands import remove as remove_command
from presentation.cli.commands import search as search_command


def _force_utf8() -> None:
    """Windows consoles default to a legacy codepage; the tree/表 output is Unicode."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="acervo", description="Semantic library: parse, ingest and search books."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    infra_command.add_parser(subparsers)
    parse_command.add_parser(subparsers)
    discover_command.add_parser(subparsers)
    ingest_command.add_parser(subparsers)
    enrich_command.add_parser(subparsers)
    consolidate_command.add_parser(subparsers)
    list_command.add_parser(subparsers)
    remove_command.add_parser(subparsers)
    search_command.add_parser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    parser = build_parser()
    parsed = parser.parse_args(argv)
    return parsed.func(parsed)


if __name__ == "__main__":
    sys.exit(main())
